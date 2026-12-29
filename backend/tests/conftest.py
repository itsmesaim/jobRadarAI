"""Shared test fakes: no paid API is ever called from tests.

- FakeEmbeddings: deterministic bag-of-words vectors, so "python fastapi"
  is closer to a Python chunk than to a "forklift warehouse" chunk.
- FakeStructuredLLM: stands in for llm.with_structured_output(...).ainvoke,
  returns queued responses (or raises queued exceptions) and records prompts.
- FakeChatLLM: plain ainvoke -> AIMessage(content=...).
- mongo_db: throwaway db on the local mongod, skipped if mongod is down.
  The name is unique per pytest run, so two runs at once (or a crashed run
  that skipped teardown) can never share or wipe each other's data.
"""

import os
import re
import secrets
import smtplib
import zlib

import pytest
from langchain_core.embeddings import Embeddings
from langchain_core.messages import AIMessage

# Tests never send traces, whatever backend/.env says. Set before config is imported.
os.environ["LANGSMITH_TRACING"] = os.environ["LANGCHAIN_TRACING_V2"] = "false"

import database  # noqa: E402
from config import settings  # noqa: E402

DIM = 64
# Set once per process via the environment: pytest imports this file as
# "conftest" and test files import it as "tests.conftest" (two module copies),
# so a plain module-level random value would differ between them.
TEST_DB = os.environ.setdefault(
    "JOBRADAR_TEST_DB", f"jobradar_pytest_{os.getpid()}_{secrets.token_hex(3)}"
)


@pytest.fixture(autouse=True)
def _per_feature_limits(monkeypatch):
    """Most limit tests exercise the per-feature counters; credits mode has its own tests."""
    monkeypatch.setattr(settings, "credits_only", False)


@pytest.fixture(autouse=True)
def _jooble_on(monkeypatch):
    """Older tests cover the Jooble crawler. test_jooble_off.py switches it off."""
    monkeypatch.setattr(settings, "jooble_enabled", True)


@pytest.fixture(autouse=True)
def _no_builtin_boards(monkeypatch):
    """The shipped list is 45 real companies. Only the tests about it turn it on."""
    monkeypatch.setattr(settings, "global_boards_enabled", False)


@pytest.fixture(autouse=True)
def _no_real_job_api_keys(monkeypatch):
    """backend/.env may hold a real JSearch key. A test must never spend its quota."""
    monkeypatch.setattr(settings, "openwebninja_api_key", "")


class _NoSMTP:
    """backend/.env holds real mail settings, so tests sent real mail to the admin."""

    def __init__(self, *a, **k):
        pass

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False

    def __getattr__(self, name):
        return lambda *a, **k: None


@pytest.fixture(autouse=True)
def _no_real_mail(monkeypatch):
    monkeypatch.setattr(smtplib, "SMTP", _NoSMTP)


@pytest.fixture
def anyio_backend():
    return "asyncio"


class FakeEmbeddings(Embeddings):
    def _vec(self, text: str) -> list[float]:
        v = [0.0] * DIM
        for tok in re.findall(r"[a-z0-9]+", text.lower()):
            v[zlib.crc32(tok.encode()) % DIM] += 1.0
        norm = sum(x * x for x in v) ** 0.5 or 1.0
        return [x / norm for x in v]

    def embed_documents(self, texts):
        return [self._vec(t) for t in texts]

    def embed_query(self, text):
        return self._vec(text)

    async def aembed_documents(self, texts):
        return self.embed_documents(texts)

    async def aembed_query(self, text):
        return self.embed_query(text)


_UNANSWERED: list[str] = []


@pytest.fixture(autouse=True)
def _every_model_call_was_answered():
    # Tests import this file as tests.conftest, a second copy with its own list.
    from tests.conftest import _UNANSWERED as asked

    asked.clear()
    yield
    assert not asked, asked[0] + ". Queue None for no answer."


class FakeStructuredLLM:
    """responses: list of pydantic objects, None (= no tool call) or Exception."""

    model = "fake-model"

    def __init__(self, responses):
        self.responses = list(responses)
        self.silent = not self.responses  # [] means "the model never answers"
        self.calls: list[list] = []

    def with_structured_output(self, schema, **kwargs):
        # The keyword and claim-check calls only take a queued answer made for them,
        # so a test that queues draft/ATS/humanize answers is not shifted by them.
        if schema.__name__ in (
            "JobKeywords",
            "Attribution",
            "Verdicts",
            "GroundingVerdict",
            "Rewrites",
            "LetterRewrite",
            "Ranking",
        ):
            return _Optional(self, schema)
        return self

    async def ainvoke(self, messages):
        self.calls.append(messages)
        if not self.responses and not self.silent:
            # Code that catches errors would hide a raise, so the test is failed at the end.
            _UNANSWERED.append(
                "FakeStructuredLLM was asked once more than it had answers"
            )
        item = self.responses.pop(0) if self.responses else None
        if isinstance(item, Exception):
            raise item
        return {"parsed": item, "raw": None}

    def prompt_text(self, call: int = -1) -> str:
        return "\n".join(m.content for m in self.calls[call])


class _Optional:
    def __init__(self, llm, schema):
        self.llm, self.schema = llm, schema

    async def ainvoke(self, messages):
        queued = self.llm.responses
        if queued and isinstance(queued[0], self.schema):
            return await self.llm.ainvoke(messages)
        return {"parsed": None, "raw": None}


class FakeChatLLM:
    model = "fake-chat"

    def __init__(self, content: str):
        self.content = content
        self.calls: list[list] = []

    async def ainvoke(self, messages):
        self.calls.append(messages)
        return AIMessage(content=self.content)


async def _one():
    return 1.0


@pytest.fixture
def fake_embeddings():
    return FakeEmbeddings()


@pytest.fixture
async def mongo_db(monkeypatch):
    monkeypatch.setattr(settings, "mongo_db", TEST_DB)
    try:
        await database.connect_to_mongo()
    except Exception as exc:  # mongod not running
        if os.environ.get(
            "CI"
        ):  # in CI a missing database is a failure, never a quiet skip
            pytest.fail(f"MongoDB not available in CI: {exc}")
        pytest.skip(f"local MongoDB not available: {exc}")
    db = database.get_database()
    assert db.name == TEST_DB and TEST_DB.startswith(
        "jobradar_pytest_"
    )  # never drop a real db
    await db.client.drop_database(TEST_DB)
    yield db
    await db.client.drop_database(TEST_DB)
    await database.close_mongo_connection()


def _tectonic_present() -> bool:
    from services.pdf_compile import TECTONIC_BIN

    return TECTONIC_BIN.exists()


# backend/bin/tectonic is not in git, so a fresh clone or CI has no LaTeX engine: tests that
# compile a real PDF are skipped there (they still run on a machine that has the binary).
needs_tectonic = pytest.mark.skipif(
    not _tectonic_present(), reason="backend/bin/tectonic not installed"
)


async def flat_price(
    provider="p",
    model="m",
    input_per_m=1.0,
    output_per_m=1.0,
    margin_pct=0.0,
    credit_value_usd=0.001,
):
    """Test pricing: $1 per 1M tokens in and out, no margin, 1 credit = $0.001, so 1000 tokens = 1 credit."""
    from services import ai_credits

    await ai_credits.set_model_price(
        provider, model, input_per_m=input_per_m, output_per_m=output_per_m
    )
    await ai_credits.set_credit_settings(margin_pct, credit_value_usd)
