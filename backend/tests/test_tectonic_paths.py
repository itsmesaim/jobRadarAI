"""TECTONIC_BIN and TECTONIC_CACHE_DIR can be set from the environment; the jail stays the same."""

import subprocess
import sys
from pathlib import Path

from services import pdf_compile
from services.pdf_compile import _BACKEND_DIR, _tool_path

BACKEND = Path(__file__).resolve().parent.parent


def test_empty_value_keeps_the_default():
    default = _BACKEND_DIR / "bin" / "tectonic"
    assert _tool_path("", default) == default
    assert _tool_path("   ", default) == default


def test_absolute_value_wins_and_relative_is_from_the_backend_folder():
    default = Path("/unused")
    assert _tool_path("/opt/tectonic-app/tectonic", default) == Path(
        "/opt/tectonic-app/tectonic"
    )
    assert _tool_path("tools/tectonic", default) == _BACKEND_DIR / "tools" / "tectonic"


def _paths_in_a_fresh_process(env: dict) -> list[str]:
    code = (
        "from services import pdf_compile as p;"
        "print(p.TECTONIC_BIN);print(p.TECTONIC_CACHE_DIR)"
    )
    # no .env is read from the working folder: run from an empty one with the backend on the path
    import os
    import tempfile

    with tempfile.TemporaryDirectory() as empty:
        out = subprocess.run(
            [sys.executable, "-c", code],
            cwd=empty,
            env={
                "PATH": os.environ.get("PATH", ""),
                "PYTHONPATH": str(BACKEND),
                "JWT_SECRET": "x" * 40,
                "DEBUG": "true",
                **env,
            },
            capture_output=True,
            text=True,
            timeout=60,
        )
    assert out.returncode == 0, out.stderr[-1500:]
    return out.stdout.split()


def test_env_vars_override_the_paths():
    got = _paths_in_a_fresh_process(
        {
            "TECTONIC_BIN": "/opt/tectonic-app/tectonic",
            "TECTONIC_CACHE_DIR": "/opt/tectonic-app/cache",
        }
    )
    assert got == ["/opt/tectonic-app/tectonic", "/opt/tectonic-app/cache"]


def test_without_env_vars_the_current_paths_are_used():
    got = _paths_in_a_fresh_process({})
    assert got == [str(BACKEND / "bin" / "tectonic"), str(BACKEND / ".tectonic_cache")]


def test_the_jail_binds_the_configured_paths_to_the_same_places(monkeypatch, tmp_path):
    monkeypatch.setattr(pdf_compile, "TECTONIC_BIN", Path("/opt/tectonic-app/tectonic"))
    monkeypatch.setattr(
        pdf_compile, "TECTONIC_CACHE_DIR", Path("/opt/tectonic-app/cache")
    )
    monkeypatch.setattr(pdf_compile.settings, "latex_sandbox", "require")
    monkeypatch.setattr(pdf_compile.shutil, "which", lambda name: "/usr/bin/bwrap")
    cmd = pdf_compile._sandbox_command(tmp_path)
    i = cmd.index("/opt/tectonic-app/tectonic")
    assert cmd[i - 1] == "--ro-bind" and cmd[i + 1] == "/opt/tectonic/tectonic"
    j = cmd.index("/opt/tectonic-app/cache")
    assert cmd[j - 1] == "--ro-bind" and cmd[j + 1] == "/opt/tectonic/cache"
    # what runs inside the jail, and the no-network / no-env flags, are unchanged
    assert cmd[-2:] == ["/opt/tectonic/tectonic", "doc.tex"]
    assert "--unshare-all" in cmd and "--clearenv" in cmd and "--die-with-parent" in cmd
    assert str(Path.home()) not in cmd
