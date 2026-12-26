from scripts.ready_rule_report import summarize
from services.readiness import gaps_new, gaps_old, newly_not_ready


def card(country, sponsorship="", active=True):
    return {
        "country": country,
        "cities": [],
        "active": active,
        "sponsorship": sponsorship,
    }


def user(**over):
    base = {
        "_id": "u1",
        "cv": {"filename": "cv.pdf"},
        "primary_role": "Engineer",
        "markets": [card("Ireland", "needed")],
        "experience_level": "mid",
        "nationality": "Indian",
        "visa_status": "Stamp 1G",
    }
    base.update(over)
    return base


def test_a_fully_answered_user_is_ready_under_both_rules():
    assert gaps_old(user()) == [] and gaps_new(user()) == []
    assert newly_not_ready(user()) == []


def test_an_active_country_without_an_answer_fails_only_the_new_rule():
    u = user(markets=[card("Ireland", "needed"), card("Germany")])
    assert gaps_old(u) == []
    assert gaps_new(u) == ["sponsorship:Germany"]
    assert newly_not_ready(u) == ["sponsorship:Germany"]


def test_remote_and_switched_off_countries_need_no_answer():
    u = user(
        markets=[
            card("Ireland", "needed"),
            card("Remote"),
            card("Germany", active=False),
        ]
    )
    assert gaps_new(u) == []


def test_no_visa_text_is_fine_when_every_country_is_answered():
    u = user(visa_status="")
    assert gaps_old(u) == ["visa_status"]
    assert gaps_new(u) == []
    assert (
        newly_not_ready(u) == []
    )  # was not ready before either, so nothing newly lost


def test_a_user_who_was_not_ready_is_never_reported():
    assert newly_not_ready(user(cv=None, markets=[card("Germany")])) == []


def test_old_users_with_flat_fields_get_their_answer_on_the_visa_country_only():
    legacy = {
        "_id": "u2",
        "cv": {"filename": "cv.pdf"},
        "primary_role": "Dev",
        "preferred_locations": ["Dublin Ireland", "Berlin Germany"],
        "visa_country": "Ireland",
        "can_work_without_sponsorship": "no",
        "nationality": "Indian",
        "visa_status": "Stamp 1G",
    }
    assert gaps_old(legacy) == []
    assert gaps_new(legacy) == ["sponsorship:Germany"]


def test_summary_counts_and_never_lists_emails():
    users = [user(), user(_id="u3", markets=[card("Germany")]), user(_id="u4", cv=None)]
    out = summarize(users)
    assert out["users"] == 3
    assert out["ready_now"] == 2
    assert out["ready_after"] == 1
    assert out["newly_not_ready"] == 1
    assert out["ids"] == ["u3"]
    assert out["reasons"] == {"sponsorship": 1}
    assert out["countries_unanswered"] == [("Germany", 1)]
