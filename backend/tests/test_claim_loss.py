"""Which job terms the claim check cost a pack, and whether the CV backs them."""

from services.claim_loss import lost_terms

MASTER = "Built FastAPI services. Used Docker and PostgreSQL daily."
TERMS = ["FastAPI", "Docker", "Kubernetes", "PostgreSQL"]


def _run(rejected, cv="Wrote Python APIs", letter=""):
    return lost_terms(
        rejected, TERMS, cv_text=cv, letter_text=letter, master_text=MASTER
    )


def test_a_term_in_a_rewritten_claim_that_the_new_text_lacks_is_lost():
    res = _run(
        [
            {
                "claim": "Shipped FastAPI services on Docker",
                "replacement": "Shipped web services",
                "outcome": "rewritten",
                "reasons": ["metric not in CV"],
            }
        ]
    )
    assert {x["term"] for x in res["lost"]} == {"FastAPI", "Docker"}
    assert res["recoverable"] == ["FastAPI", "Docker"] and res["real_gaps"] == []


def test_a_term_the_cv_does_not_have_is_a_real_gap_not_recoverable():
    res = _run(
        [
            {
                "claim": "Ran Kubernetes clusters",
                "replacement": None,
                "outcome": "dropped",
                "reasons": ["no source"],
            }
        ]
    )
    assert res["real_gaps"] == ["Kubernetes"] and res["recoverable"] == []


def test_a_term_kept_in_the_replacement_or_shipped_elsewhere_is_not_lost():
    res = _run(
        [
            {
                "claim": "Used FastAPI and Docker",
                "replacement": "Used FastAPI",
                "outcome": "rewritten",
                "reasons": ["x"],
            },
        ],
        cv="Packaged with Docker in CI",  # Docker still ships in another bullet
    )
    assert res["lost"] == []


def test_the_letter_only_counts_for_terms_the_master_cv_has():
    claim = [
        {
            "claim": "Led Kubernetes and PostgreSQL work",
            "replacement": None,
            "outcome": "dropped",
            "reasons": ["x"],
        }
    ]
    res = _run(claim, letter="I know Kubernetes and PostgreSQL")
    # PostgreSQL ships in the letter and the CV has it; Kubernetes in the letter does not count
    assert [x["term"] for x in res["lost"]] == ["Kubernetes"]


def test_no_changed_claims_means_nothing_lost():
    assert _run([])["lost"] == []
