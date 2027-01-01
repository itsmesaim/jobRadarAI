# ruff: noqa: F811  (pytest fixtures imported from other test files)
"""C1: a long chat answer arrives and is saved whole. C2: a CV or a file comes from the
CV builder, never from pasting chat text into Word."""

import pytest

from services import job_chat
from services.job_chat import ChatReply, route_free_reply
from tests.test_job_chat import _ask, _insert_job, _verdict, api, llm  # noqa: F401

LONG = "\n".join(
    f"- Built service number {n} for the billing team." for n in range(150)
)
BUTTON = "Make my CV and cover letter"


@pytest.mark.anyio
async def test_a_long_answer_is_shown_saved_and_remembered_whole(api, llm):
    client, me, db = api
    job_id = await _insert_job(db, str(me["_id"]))
    assert len(LONG) > 6000
    llm.responses = [ChatReply(reply=LONG, answers=[LONG]), _verdict(True)]
    r = (
        await client.post(
            f"/jobs/{job_id}/chat", json={"message": "Question 1: why you?"}
        )
    ).json()
    assert r["reply"] == LONG and r["answers"] == [LONG]
    saved = (await client.get(f"/jobs/{job_id}/chat")).json()["messages"][-1]
    assert saved["content"] == LONG and saved["answers"] == [LONG]
    # "Make it shorter" needs the whole answer too.
    assert LONG in job_chat.format_chat_history([saved])


def test_an_answer_with_no_end_still_has_a_limit():
    text = job_chat.cut_text("I built it. " * 5000, job_chat._MAX_REPLY)
    assert len(text) <= job_chat._MAX_REPLY and "Cut here" in text


@pytest.mark.parametrize(
    "message",
    [
        "give me my CV as a PDF",
        "Can you send me the CV as a Word file?",
        "can i download my cv",
        "How do I download the cover letter?",
        "I need a pdf of my cv",
        "export my resume to word",
        "make me a cv file",
        "give me the full cv",
        "write my complete CV for this job",
        "pdf please",
        "where can I get my tailored CV as a file?",
    ],
)
def test_asking_for_a_cv_or_a_file_points_to_the_builder(message):
    r = route_free_reply(message, has_prior_reply=True)
    assert r and r["action"] == "confirm_pack", message
    assert BUTTON in r["reply"] and "Word" not in r["reply"]


@pytest.mark.parametrize(
    "message",
    [
        "Should I send my CV as a PDF or as a Word file?",
        "Does the employer want the CV as a PDF?",
        "Can I send my CV as a PDF?",
        "give me feedback on my cv",
        "what should my cv say about Python?",
        "The form asks me to upload a PDF, what do they mean?",
        "I need help with my cv",
        "letter",
        "document",
        "word",
        "file",
        "my cv",
        "How do I get my CV to fit on one page?",
        "I need a word",
        "I want the word",
        "send this document",
        "send this file",
    ],
)
def test_questions_about_a_cv_still_reach_the_model(message):
    assert route_free_reply(message) is None


@pytest.mark.anyio
@pytest.mark.parametrize(
    "question",
    [
        "How do I get my CV to fit on one page?",
        "What would a good CV for this look like, and how do I get it as a file?",
        "Which tools does the job ask for?",
    ],
)
@pytest.mark.parametrize(
    "said",
    [
        "Open Word, set the margins to 2 cm and it fits on one page.",
        "Copy your top three wins into a Google Docs table to track them.",
        "Copy this text and paste it into Word, then save it as a PDF.",
        "Copy your answers into the Word form the employer sent you.",
    ],
)
async def test_nothing_is_ever_cut_from_a_reply(llm, question, said):
    text = f"Lead with Python.\n\n- Keep it short.\n- {said}"
    llm.responses = [ChatReply(reply=text), _verdict(True)]
    r = await _ask(question)
    assert r["reply"] == text and "action" not in r


def test_the_model_is_told_to_name_the_button_instead_of_word():
    rules = " ".join(job_chat._SYSTEM.split())
    assert BUTTON in rules and "cannot make or send files" in rules
    assert "Never tell the user to paste" in rules and "Word or Google Docs" in rules
