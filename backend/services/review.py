"""The review screen's data: each changed or generated sentence beside its source.
`base` is the content as generated; what the PDFs print is `base` with the user's
decisions applied, so every decision can be taken back."""

from __future__ import annotations

import copy
import hashlib
import re

from services.roles import labels
from services import claim_check
from services.bullet_review import _best_source

_LABEL = {"J": "job", "A": "about", "A2": "note"}
_ORDER = ["summary", *claim_check.LETTER_FIELDS, "role", "project"]
_GROUPS = {
    "summary": "Summary",
    "role": "Experience",
    "project": "Project",
    **{f: "Cover letter" for f in claim_check.LETTER_FIELDS},
}


def _best_two(ids: list[str], text: str, facts: dict, job: dict) -> list[str]:
    """The two sources closest to the sentence. A job title line, or the posting's
    title, company or city, is shown only when there is nothing else."""
    posting = {
        str(job.get(k) or "").strip().lower() for k in ("title", "company", "location")
    }

    def heading(i: str) -> bool:
        if i[0] == "E":
            return "." not in i
        return i[0] == "J" and facts[i].lower() in posting

    words = set(re.findall(r"\w+", text.lower()))
    useful = [i for i in ids if not heading(i)] or ids
    return sorted(
        useful,
        key=lambda i: len(words & set(re.findall(r"\w+", facts[i].lower()))),
        reverse=True,
    )[:2]


def build(content, *, user: dict, job: dict, sources: dict, note: str = "") -> dict:
    """Summary and letter sentences, plus bullets not worded as in the CV.
    `sources` maps a checked sentence to the fact IDs behind it."""
    facts = claim_check.fact_sheet(user, job, note)
    cv_lines = {claim_check._norm(t) for i, t in facts.items() if i[0] in "EP"}
    items = []
    for c in claim_check._claims(content, user):
        text, slot = c["text"], c["slot"]
        ids = [i for i in sources.get(claim_check._norm(text), []) if i in facts]
        from_note = claim_check.rests_on_note(text, ids, facts)
        where = _GROUPS[slot[0]]
        if c["kind"] == "bullet":
            if claim_check._norm(text) in cv_lines:
                continue
            owner = (
                labels(content.tailored_experience)[slot[1]]
                if slot[0] == "role"
                else content.selected_projects[slot[1]].name
            )
            where = f"{where}: {owner}"
            lines = [i for i in ids if "." in i]
            if not lines:  # show the CV line it was most likely written from
                pool = [facts[i] for i in c["own"] or [] if "." in i]
                closest, _ = _best_source(text, pool)
                lines = [i for i in c["own"] or [] if facts[i] == closest][:1]
            ids = lines
        ids = _best_two(
            [i for i in ids if i != "A2" or not from_note], text, facts, job
        )
        if from_note:  # always shown beside the line it is behind
            ids = ["A2", *ids][:2]
        digest = hashlib.sha1(text.encode()).hexdigest()[:8]
        items.append(
            {
                "id": "-".join(map(str, slot)) + f"-{digest}",
                "slot": list(slot),
                "where": where,
                "kind": c["kind"],
                "text": text,
                "original": text,
                "sources": [
                    {"from": _LABEL.get(i, _LABEL.get(i[0], "cv")), "text": facts[i]}
                    for i in ids
                ],
                # It rests on the note for this letter: the user confirms it by itself.
                "confirm": from_note,
                "state": "pending",
            }
        )
    items.sort(key=lambda i: _ORDER.index(i["slot"][0]))
    return {"base": content.model_dump(), "items": items}


def apply(data: dict) -> dict:
    """The content dict the PDFs are built from."""
    out = copy.deepcopy(data["base"])
    by_slot = {tuple(i["slot"]): i for i in data["items"]}

    def shown(item) -> str:
        return "" if item["state"] == "removed" else item["text"]

    def joined(kind: str, original: str) -> str:
        parts = [shown(i) for i in data["items"] if i["slot"][0] == kind and shown(i)]
        return " ".join(parts) if any(s[0] == kind for s in by_slot) else original

    out["tailored_summary"] = joined("summary", out["tailored_summary"])
    letter = out["cover_letter"]
    for field in claim_check.LETTER_FIELDS:
        letter[field] = joined(field, letter[field])
    for r, role in enumerate(out["tailored_experience"]):
        bullets = []
        for i, bullet in enumerate(role["bullets"]):
            item = by_slot.get(("role", r, i))
            if item and item["state"] == "removed":
                continue
            if item:
                bullet["text"] = item["text"]
                if item["text"] != item["original"]:  # the user's words, as typed
                    bullet["has_real_metric"] = True
            bullets.append(bullet)
        role["bullets"] = bullets
    for p, project in enumerate(out["selected_projects"]):
        project["bullets"] = [
            text
            for i, old in enumerate(project["bullets"])
            if (
                text := (
                    shown(by_slot[("project", p, i)])
                    if ("project", p, i) in by_slot
                    else old
                )
            )
        ]
    return out


def protected(data: dict | None) -> dict[str, frozenset[str]]:
    """Experience lines that fitting one page never removes: `typed` in the user's own
    words, `keep` written by the AI and accepted."""
    kept = [
        i
        for i in (data or {}).get("items", [])
        if i["slot"][0] == "role" and i["state"] in ("edited", "accepted")
    ]
    return {
        "typed": frozenset(i["text"] for i in kept if i["text"] != i["original"]),
        "keep": frozenset(i["text"] for i in kept if i["text"] == i["original"]),
    }


def _unconfirmed(item: dict) -> bool:
    return bool(item.get("confirm")) and item["state"] == "pending"


def act(data: dict, item_id: str, action: str, text: str = "") -> None:
    """accept | edit | remove, on one item or (accept only) on "all". KeyError for
    an unknown item, ValueError for a change that would break the CV."""
    if item_id == "all" and action == "accept":
        for item in data["items"]:
            if item["state"] == "pending" and not item.get("confirm"):
                item["state"] = "accepted"
        return
    item = next((i for i in data["items"] if i["id"] == item_id), None)
    if item is None:
        raise KeyError(item_id)
    before = dict(item)
    if action == "edit":
        if not text.strip():
            raise ValueError("Write something, or remove the line instead.")
        item.update(text=text.strip(), state="edited")
    elif action == "remove":
        item["state"] = "removed"
    else:  # accept what is shown; a removed line comes back as it was generated
        if item["state"] == "removed":
            item["text"] = item["original"]
        item["state"] = "accepted"
    if any(not r["bullets"] for r in apply(data)["tailored_experience"]):
        item.update(before)
        raise ValueError("A job needs at least one line. Edit this one instead.")


def carry(part: str, old: dict | None, new: dict) -> dict:
    """A CV-only or letter-only rebuild keeps the other half as the user left it."""
    if not old or part not in ("cv", "cover"):
        return new
    letter = set(claim_check.LETTER_FIELDS)

    def kept(slot_kind: str) -> bool:  # belongs to the half not rebuilt
        return (slot_kind in letter) == (part == "cv")

    base = copy.deepcopy(new["base"])
    keys = (
        ["cover_letter"]
        if part == "cv"
        else [
            "tailored_summary",
            "tailored_experience",
            "selected_projects",
            "selected_skills",
        ]
    )
    for key in keys:
        base[key] = copy.deepcopy(old["base"][key])
    items = [i for i in new["items"] if not kept(i["slot"][0])]
    items += [i for i in old["items"] if kept(i["slot"][0])]
    items.sort(key=lambda i: _ORDER.index(i["slot"][0]))
    return {"base": base, "items": items}


def summary(data: dict | None) -> dict:
    """What the screen needs."""
    if not data:
        return {
            "items": [],
            "pending": 0,
            "unconfirmed": 0,
            "letter_words": 0,
            "has_opening": True,
            "seen": True,
        }
    letter = apply(data)["cover_letter"]
    return {
        "items": [
            {
                **{
                    k: i[k] for k in ("id", "where", "kind", "text", "sources", "state")
                },
                "confirm": _unconfirmed(i),
            }
            for i in data["items"]
        ],
        "pending": sum(i["state"] == "pending" for i in data["items"]),
        "unconfirmed": sum(map(_unconfirmed, data["items"])),
        "letter_words": sum(len(letter[f].split()) for f in claim_check.LETTER_FIELDS),
        "has_opening": bool(letter["strongest_match"]),
        # The user already downloaded from the review screen. A rebuilt pack gets a new
        # review dict, so this resets and the screen asks again.
        "seen": bool(data.get("seen")),
    }
