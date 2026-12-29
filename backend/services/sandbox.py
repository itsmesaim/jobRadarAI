"""Run a parser on a stranger's file in its own process, with a time and memory limit.

A thread does not help: the parsers hold the interpreter lock, and cannot be stopped."""

import asyncio
import multiprocessing

_MEMORY = 768 * 1024 * 1024  # on top of what the process needs to start
_SLOTS = asyncio.Semaphore(2)

_context = multiprocessing.get_context("forkserver")
# The server process imports the parser once, so each file does not pay for it again.
_context.set_forkserver_preload(["services.cv_parser"])

TOO_HEAVY = "This file takes too much work to read. Save your CV as a normal PDF and upload that."


def _child(pipe, fn, args) -> None:
    try:
        import resource

        with open("/proc/self/statm") as f:
            used = int(f.read().split()[0]) * resource.getpagesize()
        resource.setrlimit(resource.RLIMIT_AS, (used + _MEMORY, used + _MEMORY))
    except (ImportError, OSError, ValueError):  # not Linux: the time limit still holds
        pass
    try:
        answer = (None, fn(*args))
    except MemoryError:
        answer = ("value", TOO_HEAVY)
    except ValueError as e:
        answer = ("value", str(e))
    except BaseException as e:
        answer = ("other", f"{type(e).__name__}: {e}")
    pipe.send(answer)


def _run(fn, args, seconds: float):
    receive, send = _context.Pipe(duplex=False)
    process = _context.Process(target=_child, args=(send, fn, args), daemon=True)
    process.start()
    send.close()
    try:
        if not receive.poll(seconds):
            raise ValueError(TOO_HEAVY)
        try:
            kind, value = receive.recv()
        except EOFError:  # the process died: the memory limit inside a C library
            raise ValueError(TOO_HEAVY)
    finally:
        process.kill()
        process.join()
    if kind == "value":
        raise ValueError(value)
    if kind == "other":
        raise RuntimeError(value)
    return value


async def run_limited(fn, *args, seconds: float = 20):
    """fn(*args) in a new process. `fn` and `args` must be picklable."""
    async with _SLOTS:
        return await asyncio.to_thread(_run, fn, args, seconds)
