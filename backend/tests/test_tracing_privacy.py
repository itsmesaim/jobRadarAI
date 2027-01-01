"""What leaves for LangSmith. The client is the real one; only its HTTP session is fake, so these
tests read the bytes that would be sent. Nothing touches the network."""

import importlib
import inspect
import json
import os
import pkgutil
import re
from functools import partial
from pathlib import Path
from types import SimpleNamespace

import httpx
import langsmith
import pytest
from langchain_core.messages import HumanMessage
from langchain_core.runnables import RunnableLambda
from langchain_openai import ChatOpenAI
from langsmith import utils as ls_utils
from pydantic import BaseModel

import services
from services import cv_parser, rating, tracing

# One marker per kind of private text. Each must be absent from every byte sent.
CV = "Riley Quinn led CVMARKER at Acme"
CONTACTS = ["riley.quinn@example.com", "+353 87 123 4567"]
HASH = "HASHMARKER"
TEXT = f"{CV}, {CONTACTS[0]}, {CONTACTS[1]}"
MARKERS = ["CVMARKER", "Riley", *CONTACTS, HASH]
USER = {
    "_id": "64b000000000000000000001",
    "name": "Riley Quinn",
    "email": CONTACTS[0],
    "password_hash": HASH,
    "cv": {"raw_text": TEXT, "structured": {"name": "Riley Quinn", "summary": TEXT}},
}


class Session:
    """Stands in for the HTTP session and keeps what was sent."""

    def __init__(self):
        self.sent = []

    def request(self, method, url, **kw):
        self.sent.append(f"{url} {kw.get('data')!r} {kw.get('json')!r}")
        return httpx.Response(200, json={}, request=httpx.Request(method, url))

    def mount(self, *a):
        pass

    def close(self):
        pass

    @property
    def text(self):
        return "\n".join(self.sent)


def _clear_sdk_caches():
    ls_utils.get_env_var.cache_clear()
    ls_utils.get_tracer_project.cache_clear()


@pytest.fixture
def turn_on(monkeypatch):
    """Tracing as main.py starts it, with a fake session under the client."""
    before = dict(os.environ)

    def start(send_content=False):
        session = Session()
        monkeypatch.setattr(
            tracing,
            "Client",
            partial(langsmith.Client, session=session, auto_batch_tracing=False),
        )
        tracing.apply_env(
            SimpleNamespace(
                langsmith_tracing=True,
                langsmith_endpoint="http://langsmith.invalid",
                langsmith_api_key="k",
                langsmith_project="p",
                langsmith_send_content=send_content,
            )
        )
        _clear_sdk_caches()
        return session

    yield start
    langsmith.configure(client=None)
    os.environ.clear()
    os.environ.update(before)
    _clear_sdk_caches()


def _flush():
    from langchain_core.tracers.langchain import wait_for_all_tracers

    wait_for_all_tracers()


def _nothing_private(session):
    _flush()
    assert session.sent, "nothing was traced, so this proves nothing"
    assert [m for m in MARKERS if m in session.text] == []


def _model(answer=TEXT, status=200, tool=None):
    """The real OpenAI class over a fake transport."""
    message = {"role": "assistant", "content": answer}
    if tool:
        call = {"name": tool, "arguments": json.dumps({"text": answer})}
        message = {
            "role": "assistant",
            "content": None,
            "tool_calls": [{"id": "c1", "type": "function", "function": call}],
        }
    body = {
        "id": "r1",
        "object": "chat.completion",
        "created": 1,
        "model": "gpt-test",
        "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
        "usage": {"prompt_tokens": 4321, "completion_tokens": 7, "total_tokens": 4328},
    }
    if status != 200:
        body = {"error": {"message": f"refused: {TEXT}", "type": "bad", "code": "bad"}}
    transport = httpx.MockTransport(lambda r: httpx.Response(status, json=body))
    return ChatOpenAI(
        model="gpt-test",
        api_key="sk-test",
        max_retries=0,
        http_async_client=httpx.AsyncClient(transport=transport),
    )


def _traced():
    for info in pkgutil.iter_modules(services.__path__):
        module = importlib.import_module(f"services.{info.name}")
        for name, fn in vars(module).items():
            if (
                getattr(fn, "__langsmith_traceable__", False)
                and fn.__module__ == module.__name__
            ):
                yield pytest.param(fn, id=f"{info.name}.{name}")


TRACED = list(_traced())


def test_every_traced_function_is_found_and_the_right_one_is_traced():
    ids = {p.id for p in TRACED}
    assert {
        "cv_parser.parse_cv_with_llm",
        "rating.rate_job_for_user",
        "rating._rate_all",
        "rating.roast_job_fit",
        "rating.generate_job_brief",
        "job_chat.reply_to_job_chat",
        "apply_pack.generate_apply_pack_stream",
        "pack_quality.check_pack",
    } <= ids
    assert not hasattr(rating._current_calibration, "__langsmith_traceable__")


def test_nothing_uses_the_raw_decorator():
    root = Path(services.__file__).parents[1]
    raw = [
        str(f.relative_to(root))
        for d in ("services", "routes", "core", "models")
        for f in (root / d).rglob("*.py")
        if re.search(r"^\s*(from|import) langsmith\b", f.read_text(), re.M)
    ]
    assert raw == ["services/tracing.py"]


@pytest.mark.parametrize("fn", TRACED)
# An error text is content, so with content on only the arguments and result are checked.
@pytest.mark.parametrize(
    "send_content,fails", [(False, False), (False, True), (True, False)]
)
def test_a_traced_functions_arguments_and_result_stay_here(
    turn_on, fn, send_content, fails
):
    """Each real function's own arguments, all holding private text. Its body is not run."""
    session = turn_on(send_content)
    real = fn.__wrapped__

    def body(*a, **k):
        if fails:
            raise ValueError(TEXT)
        return {"reply": TEXT, "user": USER, "structured": USER["cv"], "score": 7}

    body.__signature__ = inspect.signature(real)
    traced = tracing.trace(real.__name__)(body)
    args = {
        name: USER if name == "user" else {"a": TEXT, "b": [USER]} if i % 2 else TEXT
        for i, name in enumerate(inspect.signature(real).parameters)
    }
    try:
        traced(**args)
    except ValueError:
        pass
    _nothing_private(session)
    if "user" in args:
        assert USER["_id"] in session.text


@pytest.mark.anyio
@pytest.mark.parametrize("hide_io", ["true", "false", ""])
async def test_model_calls_send_counts_but_no_text(turn_on, monkeypatch, hide_io):
    monkeypatch.setenv("LANGSMITH_HIDE_IO", hide_io)
    session = turn_on()
    await _model().ainvoke([HumanMessage(TEXT)])
    _nothing_private(session)
    assert "gpt-test" in session.text and "4321" in session.text


@pytest.mark.anyio
async def test_structured_answers_and_their_errors_send_no_text(turn_on):
    class Answer(BaseModel):
        text: str

    class Number(BaseModel):
        text: int

    session = turn_on()
    for schema in (Answer, Number):  # the second cannot be read: the error quotes it
        llm = _model(tool=schema.__name__).with_structured_output(
            schema, include_raw=True, method="function_calling"
        )
        await llm.ainvoke([HumanMessage(TEXT)])
        try:
            await (
                _model(tool=schema.__name__)
                .with_structured_output(schema, method="function_calling")
                .ainvoke([HumanMessage(TEXT)])
            )
        except ValueError:
            pass
    _nothing_private(session)


@pytest.mark.anyio
async def test_a_provider_error_sends_only_its_class(turn_on):
    session = turn_on()
    with pytest.raises(Exception, match="refused"):
        await _model(status=400).ainvoke([HumanMessage(TEXT)])
    _nothing_private(session)
    assert "BadRequestError" in session.text


@pytest.mark.anyio
async def test_graph_state_and_settings_send_no_text(turn_on):
    """LangChain copies plain values in `configurable` into the trace's metadata."""
    session = turn_on()
    step = RunnableLambda(lambda state: {"draft": state["master_cv"]})
    await step.ainvoke(
        {"master_cv": TEXT, "user": USER},
        config={"configurable": {"note": TEXT}, "metadata": {"who": CONTACTS[0]}},
    )
    _nothing_private(session)


@pytest.mark.anyio
async def test_a_real_cv_read_sends_no_cv(turn_on, monkeypatch):
    """The whole path, with an answer that is not JSON: that error quotes the answer."""

    async def pick(*a, **k):
        return SimpleNamespace(llm=_model(), provider="openai", model="gpt-test")

    monkeypatch.setattr(cv_parser, "pick_llm", pick)
    monkeypatch.setattr(cv_parser, "record_from_llm_response", pick)
    session = turn_on()
    with pytest.raises(ValueError, match="could not read your CV"):
        await cv_parser.parse_cv_with_llm(TEXT, user=USER)
    _nothing_private(session)
    assert "parse_cv_with_llm" in session.text and USER["_id"] in session.text


@pytest.mark.anyio
async def test_content_is_sent_only_when_asked_for(turn_on):
    session = turn_on(send_content=True)
    await _model().ainvoke([HumanMessage(TEXT)])
    _flush()
    assert "CVMARKER" in session.text


def test_content_is_off_unless_set():
    from config import Settings

    assert Settings.model_fields["langsmith_send_content"].default is False


def test_off_is_off_whatever_the_sdk_would_read(monkeypatch):
    for k in ("LANGSMITH_TRACING", "LANGSMITH_TRACING_V2", "LANGCHAIN_TRACING_V2"):
        monkeypatch.setenv(k, "true")
    tracing.apply_env(SimpleNamespace(langsmith_tracing=False))
    _clear_sdk_caches()
    assert not ls_utils.tracing_is_enabled()
