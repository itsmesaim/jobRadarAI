"""FAQ answers need a close vector match when embeddings exist; unrelated asks fall through."""

import pytest

from services import faq_rag


@pytest.mark.parametrize(
    "dist,answered",
    [(0.3, True), (0.9, True), (1.19, False), (1.7, False)],
)
def test_vector_distance_gate(monkeypatch, dist, answered):
    monkeypatch.setattr(faq_rag, "_vector_best", lambda q: ("who-built", dist))
    out = faq_rag.answer_from_faq("who made this app")
    assert bool(out and not out["refuse"]) is answered
    if answered:
        assert out["faq_ids"] == ["who-built"]


def test_vector_pick_beats_keyword_pick(monkeypatch):
    monkeypatch.setattr(faq_rag, "_vector_best", lambda q: ("privacy", 0.5))
    assert faq_rag.answer_from_faq("is my cv safe with you")["faq_ids"] == ["privacy"]


def test_without_embeddings_it_still_answers_by_keywords(monkeypatch):
    monkeypatch.setattr(faq_rag, "_vector_best", lambda q: None)
    monkeypatch.setattr(faq_rag, "_get_vector_index", lambda: None)
    assert faq_rag.answer_from_faq("who built jobradar")["faq_ids"] == ["who-built"]


def test_new_entries_exist_and_have_no_em_dashes():
    ids = {f["id"]: f for f in faq_rag.list_faq()}
    assert {"two-step", "ai-busy", "models", "privacy"} <= set(ids)
    assert "tokens" not in ids["models"]["answer"].lower()
    for f in ids.values():
        assert "—" not in f["answer"] and "→" not in f["answer"]
