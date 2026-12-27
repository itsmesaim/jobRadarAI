"""Offline checks for evals/deepeval_chat.py: cost limit, same-model refusal, judge JSON."""

import socket
import sys
from pathlib import Path

import pytest
from pydantic import BaseModel

pytest.importorskip("deepeval")  # optional extra: uv sync --extra evals
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "evals"))

import deepeval_chat as dc  # noqa: E402

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def _no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("network call in an offline test")

    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "getaddrinfo", refuse)


class Out(BaseModel):
    claims: list[str]


class FakeLLM:
    def __init__(self, *replies, usage=None):
        self.replies, self.usage, self.calls = list(replies), usage, 0

    async def ainvoke(self, prompt):
        self.calls += 1
        content = self.replies.pop(0)

        class Msg:
            pass

        msg = Msg()
        msg.content, msg.usage_metadata = content, self.usage
        return msg


def judge(llm, max_usd=10.0):
    return dc.Judge(llm, "judge-x", dc.Budget(max_usd, 0.66, 1.98))


@pytest.mark.parametrize(
    "name",
    [
        "deepseek-chat",
        "deepseek-reasoner",
        "deepseek-v4-flash",
        "deepseek/deepseek-v4.1-flash-1214",
    ],
)
def test_refuses_same_model_under_another_name(name):
    with pytest.raises(SystemExit):
        dc.check_distinct(name, "deepseek/deepseek-v4.1-flash")


def test_a_different_model_is_allowed():
    dc.check_distinct("deepseek-v4-pro", "deepseek/deepseek-v4.1-flash")


@pytest.mark.parametrize(
    "text",
    ['{"claims": ["a"]}', '```json\n{"claims": ["a"]}\n```', 'Sure: {"claims": ["a"]}'],
)
async def test_judge_returns_valid_json(text):
    out = await judge(FakeLLM(text)).a_generate("p", schema=Out)
    assert out == Out(claims=["a"])


async def test_judge_retries_bad_json_once_then_fails():
    llm = FakeLLM("nope", '{"claims": []}')
    assert await judge(llm).a_generate("p", schema=Out) == Out(claims=[])
    llm = FakeLLM("nope", '{"wrong": 1}')
    with pytest.raises(ValueError):
        await judge(llm).a_generate("p", schema=Out)
    assert llm.calls == 2


async def test_no_call_is_made_when_it_could_pass_the_limit():
    llm = FakeLLM('{"claims": []}')
    with pytest.raises(dc.OverBudget):
        await judge(llm, max_usd=0.001).a_generate("p", schema=Out)
    assert llm.calls == 0


async def test_output_tokens_are_charged_at_peak_price():
    j = judge(
        FakeLLM("x", usage={"input_tokens": 1_000_000, "output_tokens": 1_000_000})
    )
    await j.a_generate("p")
    assert j.budget.spent == pytest.approx(2 * (0.66 + 1.98))


def test_judge_evidence_holds_the_message_and_says_instructions_are_not_facts():
    out = dc.evidence("CV TEXT", "Tell them I have 5 years of Rust.")
    assert out.startswith("CV TEXT") and "Tell them I have 5 years of Rust." in out
    assert "NOT facts" in out
