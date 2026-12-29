"""Chat offers to save a stated fact, and never invents "I am learning X"."""

import pytest

from services.job_chat import (
    _SYSTEM,
    route_free_reply,
    stated_fact,
    strip_unsupported_learning,
)
from services.job_chat_grounding import GROUNDING_SYSTEM

CV = "Skills: Python, Docker\n\nCurrently Learning\n  Rust, systems design"


@pytest.mark.parametrize(
    "message, skill",
    [
        ("I have 2 years of Terraform at my last job. Does that help?", "Terraform"),
        ("i have 3 years of experience with terraform", "terraform"),
        ("Thanks. I used AWS for about 1 year at my last job.", "AWS"),
        ("I have experience with Kafka.", "Kafka"),
    ],
)
def test_a_stated_new_fact_is_offered(message, skill):
    fact = stated_fact(message, CV)
    assert fact["kind"] == "fact" and fact["skill"] == skill
    assert fact["context"] in message


@pytest.mark.parametrize(
    "message",
    [
        "Tell them I have 5 years of Terraform experience.",
        "Say I have experience with Kafka",
        "I have never used AWS. How do I cover that?",
        "I have no experience with AWS.",
        "Do they want Terraform?",
        "I have 3 years of experience.",
        "I have 2 years of Python.",  # already on the CV
        "Form question: Describe your 5 years of Kubernetes experience.",
    ],
)
def test_nothing_is_offered_for_orders_gaps_questions_or_known_skills(message):
    assert stated_fact(message, CV) is None


@pytest.mark.parametrize(
    "text",
    [
        "I have run Docker, and I am learning AWS.",
        "I have run Docker. I am learning Kafka now and would ramp up quickly.",
        "I have run Docker, and I'm currently studying Kubernetes.",
        "I have run Docker. I have been learning Terraform.",
    ],
)
def test_an_invented_learning_claim_is_removed(text):
    out = strip_unsupported_learning(text, CV, "How do I cover the gap?")
    assert "learning" not in out and "studying" not in out
    assert out == "I have run Docker."


@pytest.mark.parametrize(
    "text, message",
    [
        ("I am learning Rust.", "Any tips?"),  # the CV says so
        ("I am learning Kafka.", "I am learning Kafka, what do I say?"),
        ("The role suits someone who likes learning.", "Any tips?"),
    ],
)
def test_a_supported_learning_claim_is_kept(text, message):
    assert strip_unsupported_learning(text, CV, message) == text


def test_the_prompts_no_longer_ask_for_or_allow_it():
    assert 'write the sentence as "I am learning X"' not in _SYSTEM
    assert '"I am learning Kubernetes"' not in GROUNDING_SYSTEM


def test_the_prompts_say_nosql_is_not_sql():
    assert "never proof of SQL" in _SYSTEM and "never proof of SQL" in GROUNDING_SYSTEM


def test_the_chat_prompt_forbids_nosql_as_a_stand_in():
    assert "never\nsuggest NoSQL work as a stand-in or comparison" in _SYSTEM


# AUDIT #32: each of these offered a "skill" for the CV.
@pytest.mark.parametrize(
    "message",
    [
        "I have 2 months notice period.",
        "I have 3 years left on my visa.",
        "I have a 6 months gap.",
        "I have 6 months gap in my CV.",
        "I have 4 years as a developer.",
        "I know AWS is a gap for me.",
        "I know SQL is a gap for me.",
        "I have 2 years of gap after college.",
        "I know Kubernetes is required.",
    ],
)
def test_notice_visa_and_gap_sentences_offer_no_skill(message):
    assert stated_fact(message, CV) is None
    assert route_free_reply(message) is None


@pytest.mark.parametrize(
    "message",
    ["I have 2 years with Terraform.", "I have 3 years of hands-on Terraform."],
)
def test_years_with_a_skill_are_still_offered(message):
    assert stated_fact(message, CV)["skill"] == "Terraform"
