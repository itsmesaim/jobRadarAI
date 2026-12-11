"""Smaller services: pasted-JD field extraction, JD stub detection, AI usage
accounting and the rating-calibration feedback block.
No LLM or SMTP is called.
"""

import pytest
from bson import ObjectId
from langchain_core.messages import AIMessage

from services import ai_usage, calibration, jd_extract
from services.jd_text import MIN_JD_LENGTH, is_incomplete_jd

# ── jd_extract.extract_fields (rules only) ──────────────────────────────────


def test_extract_title_company_salary_visa_from_page_copy():
    f = jd_extract.extract_fields(
        "Skip to content\nFull Stack Engineer at Licorne Society\nParis, France\n"
        "Salary: €45,000 - €60,000 per year\nWe are unable to sponsor visas."
    )
    assert (f["title"], f["company"]) == ("Full Stack Engineer", "Licorne Society")
    assert f["salary_text"].startswith("€45,000") and f["visa"] == "not_offered"
    assert f["source"] == "rules"


def test_extract_labelled_fields():
    f = jd_extract.extract_fields(
        "Job title: Backend Dev\nCompany: Acme Ltd\nLocation: Dublin\nWe sponsor visas."
    )
    assert (f["title"], f["company"], f["location"], f["visa"]) == (
        "Backend Dev",
        "Acme Ltd",
        "Dublin",
        "offered",
    )


def test_extract_skips_page_chrome_and_finds_about_company():
    f = jd_extract.extract_fields(
        "Apply\nSave\nData Engineer\nAbout Northwind Labs\nNo pay."
    )
    assert (f["title"], f["company"], f["salary_text"]) == (
        "Data Engineer",
        "Northwind Labs",
        "",
    )


def test_extract_company_from_is_a_sentence():
    f = jd_extract.extract_fields("ML Engineer\nGlobex Corp is a fast growing startup.")
    assert f["company"] == "Globex Corp"


def test_extract_nothing_found_returns_empty_not_guess():
    f = jd_extract.extract_fields("Remote\nhello")
    assert f["company"] == "" and f["salary_text"] == "" and f["visa"] == ""
    assert jd_extract.extract_fields("")["title"] == ""
    assert jd_extract.extract_fields(None)["title"] == ""


def test_conflicting_visa_signals_are_unknown():
    f = jd_extract.extract_fields("Dev\nWe sponsor visas. US citizens only.")
    assert f["visa"] == ""


@pytest.mark.parametrize(
    "text,expected_start",
    [
        ("Pay: $120k - $150k a year", "$120k"),
        ("€55.000 per year", "€55.000"),
        ("GBP 40,000 to GBP 50,000", "GBP 40,000"),
        ("₹12,00,000 per annum", "₹12,00,000"),
    ],
)
def test_salary_formats(text, expected_start):
    assert jd_extract.extract_fields("Dev\n" + text)["salary_text"].startswith(
        expected_start
    )


def test_extracted_values_are_capped_and_control_chars_removed():
    f = jd_extract.extract_fields(
        "Job title: " + "A\x07" * 60 + "\nCompany: " + "B" * 79
    )
    assert "\x07" not in f["title"] and len(f["title"]) <= 100
    assert len(f["company"]) <= 80


@pytest.mark.anyio
async def test_llm_title_company_parses_json_and_survives_garbage(monkeypatch):
    from tests.conftest import FakeChatLLM

    monkeypatch.setattr(
        jd_extract,
        "get_llm",
        lambda: FakeChatLLM('Sure: {"title": "QA Lead", "company": "Initech"}'),
    )

    async def no_record(*a, **k):
        return None

    monkeypatch.setattr(jd_extract, "record_from_llm_response", no_record)
    got = await jd_extract.llm_title_company("text", "u1")
    assert got == {"title": "QA Lead", "company": "Initech", "location": ""}

    monkeypatch.setattr(jd_extract, "get_llm", lambda: FakeChatLLM("no json here"))
    assert await jd_extract.llm_title_company("text", "u1") == {}


# ── jd_text.is_incomplete_jd ────────────────────────────────────────────────


def test_incomplete_jd_thresholds():
    assert is_incomplete_jd("")
    assert is_incomplete_jd(None)
    assert is_incomplete_jd("x" * (MIN_JD_LENGTH - 1))
    assert not is_incomplete_jd("x" * MIN_JD_LENGTH)
    assert is_incomplete_jd(
        "   " + "x" * (MIN_JD_LENGTH - 1) + "   "
    )  # whitespace ignored


def test_linkedin_stub_is_incomplete_even_if_long():
    stub = (
        "Job title: Dev\nCompany: Acme\n"
        + "Location: Berlin " * 20
        + "\nSource listing: x"
    )
    assert len(stub) > MIN_JD_LENGTH and is_incomplete_jd(stub)


# ── ai_usage ────────────────────────────────────────────────────────────────


@pytest.mark.parametrize(
    "meta,expected",
    [
        (
            {
                "token_usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 5,
                    "total_tokens": 15,
                }
            },
            (10, 5, 15),
        ),  # OpenAI
        ({"usage": {"input_tokens": 7, "output_tokens": 3}}, (7, 3, 10)),  # Anthropic
        (
            {
                "usage": {
                    "prompt_token_count": 4,
                    "candidates_token_count": 6,
                    "total_token_count": 10,
                }
            },
            (4, 6, 10),
        ),  # Gemini
        (
            {
                "llm_output": {
                    "token_usage": {"prompt_tokens": 2, "completion_tokens": 1}
                }
            },
            (2, 1, 3),
        ),
        ({}, (0, 0, 0)),
    ],
)
def test_parse_token_usage_provider_shapes(meta, expected):
    u = ai_usage.parse_token_usage(AIMessage(content="x", response_metadata=meta))
    assert (u["prompt_tokens"], u["completion_tokens"], u["total_tokens"]) == expected


def test_parse_token_usage_raw_dict():
    assert (
        ai_usage.parse_token_usage({"usage": {"input_tokens": 1, "output_tokens": 1}})[
            "total_tokens"
        ]
        == 2
    )


def test_cost_estimate_off_without_rates(monkeypatch):
    for k in ("prompt", "completion", "embedding"):
        monkeypatch.setattr(ai_usage.settings, f"ai_cost_per_1k_{k}_tokens", 0.0)
    assert ai_usage._estimate_cost_usd(10_000, 10_000) == 0.0


def test_cost_estimate_with_rates(monkeypatch):
    monkeypatch.setattr(ai_usage.settings, "ai_cost_per_1k_prompt_tokens", 0.5)
    monkeypatch.setattr(ai_usage.settings, "ai_cost_per_1k_completion_tokens", 1.5)
    monkeypatch.setattr(ai_usage.settings, "ai_cost_per_1k_embedding_tokens", 0.02)
    assert ai_usage._estimate_cost_usd(2000, 1000, 5000) == pytest.approx(
        1.0 + 1.5 + 0.1
    )


def test_format_ai_usage_defaults_for_new_user():
    out = ai_usage.format_ai_usage({})
    assert out["lifetime"]["total_tokens"] == 0 and out["today"]["llm_calls"] == 0
    assert out["this_month"]["month"] == ai_usage._current_month_key()


@pytest.fixture
async def usage_user(mongo_db):
    return str(
        (await mongo_db.users.insert_one({"email": "tester@example.com"})).inserted_id
    )


@pytest.mark.anyio
async def test_record_ai_usage_increments_all_buckets(
    mongo_db, usage_user, monkeypatch
):
    from tests.conftest import flat_price

    await flat_price(
        "openai", "m", input_per_m=1.0, output_per_m=2.0
    )  # 1000 in + 500 out = $0.002 = 2 credits
    for _ in range(2):
        await ai_usage.record_ai_usage(
            usage_user,
            operation="rating",
            provider="openai",
            model="m",
            prompt_tokens=1000,
            completion_tokens=500,
        )
    u = await mongo_db.users.find_one({"_id": ObjectId(usage_user)})
    ai = u["usage"]["ai"]
    assert (
        ai["total_tokens"] == 4000 and ai["llm_calls"] == 2
    )  # quota units: 4 credits x 1000
    assert (
        ai["prompt_tokens"] == 2000 and ai["completion_tokens"] == 1000
    )  # real tokens stay real
    assert ai["estimated_cost_usd"] == pytest.approx(0.004)
    assert ai["by_operation"]["rating"] == {
        "calls": 2,
        "tokens": 4000,
        "cost_usd": pytest.approx(0.004),
    }
    assert u["usage"]["ai_daily"]["total_tokens"] == 4000
    assert u["usage"]["ai_month"]["total_tokens"] == 4000
    assert ai["model_last"] == "m"


@pytest.mark.anyio
async def test_new_month_resets_month_bucket(mongo_db, usage_user):
    await mongo_db.users.update_one(
        {"_id": ObjectId(usage_user)},
        {"$set": {"usage.ai_month": {"month": "1999-01", "total_tokens": 99999}}},
    )
    await ai_usage.record_ai_usage(
        usage_user, operation="op", provider="p", model="m", prompt_tokens=10
    )
    month = (await mongo_db.users.find_one({"_id": ObjectId(usage_user)}))["usage"][
        "ai_month"
    ]
    assert (
        month["month"] == ai_usage._current_month_key()
        and month["total_tokens"] == 1000
    )  # a tiny call still costs the 1 credit minimum (1000 quota units)


@pytest.mark.anyio
async def test_record_from_llm_response_estimates_from_chars(mongo_db, usage_user):
    await ai_usage.record_from_llm_response(
        usage_user,
        AIMessage(content="x"),
        operation="chat",
        provider="p",
        model="m",
        prompt_chars=400,
        completion_chars=40,
    )
    ai = (await mongo_db.users.find_one({"_id": ObjectId(usage_user)}))["usage"]["ai"]
    assert (ai["prompt_tokens"], ai["completion_tokens"]) == (100, 10)


@pytest.mark.anyio
async def test_record_usage_without_user_is_noop(mongo_db):
    await ai_usage.record_ai_usage("", operation="op", provider="p", model="m")
    await ai_usage.record_from_llm_response("u", None, operation="op")
    assert await mongo_db.users.count_documents({}) == 0


@pytest.mark.anyio
async def test_embedding_usage_has_minimum_per_document(mongo_db, usage_user):
    await ai_usage.record_embedding_usage(usage_user, num_documents=3, total_chars=0)
    ai = (await mongo_db.users.find_one({"_id": ObjectId(usage_user)}))["usage"]["ai"]
    assert ai["embedding_tokens"] == 150 and ai["embedding_calls"] == 3
    assert ai["llm_calls"] == 0


# Reminder e-mail rendering: tests/test_digest_email.py


# ── calibration feedback ────────────────────────────────────────────────────


def test_feedback_block_lines():
    block = calibration._build_feedback_block(
        [
            {
                "title": "Dev",
                "score": 8,
                "verdict": "good",
                "stars": 2,
                "comment": "too high",
            },
            {
                "title": "QA",
                "score": 4,
                "verdict": "weak",
                "stars": None,
                "comment": "",
            },
        ]
    )
    lines = block.splitlines()
    assert lines[0] == (
        "- Dev: AI scored 8/10 (good) - user rated the rating itself "
        '2/5 stars - user said: "too high"'
    )
    assert lines[1] == "- QA: AI scored 4/10 (weak)"


@pytest.mark.anyio
async def test_collect_feedback_only_this_user_and_non_empty(mongo_db):
    await mongo_db.jobs.insert_many(
        [
            {
                "title": "Mine",
                "ratings": {"u1": {"score": 7, "verdict": "ok"}},
                "rating_feedback": {"u1": {"stars": 3, "comment": "meh"}},
            },
            {
                "title": "Empty",
                "rating_feedback": {"u1": {"stars": None, "comment": ""}},
            },
            {
                "title": "Theirs",
                "rating_feedback": {"u2": {"stars": 5, "comment": "great"}},
            },
        ]
    )
    entries = await calibration._collect_feedback_entries(mongo_db, "u1")
    assert [e["title"] for e in entries] == ["Mine"]
    assert entries[0]["score"] == 7 and entries[0]["comment"] == "meh"
