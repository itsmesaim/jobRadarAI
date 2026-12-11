"""Golden cases for the apply pack regression set.

Each case: a master CV, a job, ATS term lists, and a GOOD pack that must pass.
Mutations in test_pack_regression.py break one thing at a time; each must be caught.
"""

import services.apply_pack as ap

_LETTER = dict(
    strongest_match="Your billing platform runs on FastAPI and PostgreSQL, which is the stack I work in every day.",
    concrete_example=(
        "At Fictional Labs I rebuilt the invoicing service in FastAPI, moved it to PostgreSQL, and cut the "
        "nightly run from 4 hours to 35 minutes. Billing errors reported by support fell by 40%, because "
        "the new service validated every line item before it was stored."
    ),
    gaps_named=[
        "Gap: Kubernetes in production. Prep: my deployments use Docker on managed hosts, so run a small cluster locally."
    ],
    why_this_job="Owning invoicing and billing corrections end to end is the kind of work I want to do next.",
    close="I would like to talk about how your team handles invoice corrections and where I could help.",
)


def backend_case():
    structured = {
        "experience": [
            {
                "company": "Fictional Labs",
                "bullets": [
                    "Rebuilt invoicing service in FastAPI and PostgreSQL, cutting nightly run from 4 hours to 35 minutes",
                    "Reduced billing errors reported by support by 40% with line item validation",
                    "Containerised services with Docker for 12 internal teams",
                ],
            },
            {
                "company": "Northwind Systems",
                "bullets": [
                    "Maintained Python ETL jobs feeding 3 dashboards",
                    "Wrote unit tests with pytest raising coverage to 80%",
                ],
            },
        ],
        "projects": [],
        "skills": [
            {"category": "Backend", "items": ["Python", "FastAPI", "PostgreSQL"]},
            {"category": "Tools", "items": ["Docker", "pytest", "GitHub Actions"]},
        ],
    }
    master = (
        "\n".join(
            f"{e['company']}\n" + "\n".join(e["bullets"])
            for e in structured["experience"]
        )
        + "\n5 years of experience\nPython FastAPI PostgreSQL Docker pytest GitHub Actions"
    )
    content = ap.ApplyPackContent(
        ats_alignment_pct=0,
        ats_keywords_matched=["Python", "FastAPI", "PostgreSQL", "Docker"],
        ats_keywords_missing=["Kubernetes"],
        tailored_summary="Backend developer with 5 years building billing and data services in Python, FastAPI and PostgreSQL.",
        tailored_experience=[
            ap.TailoredRole(
                company="Fictional Labs",
                bullets=[
                    ap.TailoredBullet(
                        text="Rebuilt the invoicing service in FastAPI and PostgreSQL, cutting the nightly run from 4 hours to 35 minutes",
                        has_real_metric=True,
                    ),
                    ap.TailoredBullet(
                        text="Reduced billing errors reported by support by 40% by validating every line item",
                        has_real_metric=True,
                    ),
                    ap.TailoredBullet(
                        text="Containerised services with Docker for 12 internal teams",
                        has_real_metric=True,
                    ),
                ],
            ),
            ap.TailoredRole(
                company="Northwind Systems",
                bullets=[
                    ap.TailoredBullet(
                        text="Maintained Python ETL jobs feeding 3 dashboards",
                        has_real_metric=True,
                    ),
                    ap.TailoredBullet(
                        text="Raised pytest coverage to 80%", has_real_metric=True
                    ),
                ],
            ),
        ],
        cover_letter=ap.CoverLetterParts(**_LETTER),
        selected_skills=[
            ap.SelectedSkillGroup(
                category="Backend", items=["Python", "FastAPI", "PostgreSQL"]
            ),
            ap.SelectedSkillGroup(category="Tools", items=["Docker", "pytest"]),
        ],
    )
    return {
        "name": "backend",
        "master": master,
        "structured": structured,
        "content": content,
    }


def junior_case():
    """Thin CV, no metrics anywhere: the pack must not invent any."""
    structured = {
        "experience": [
            {
                "company": "Corner Cafe",
                "bullets": [
                    "Handled customer orders and the till",
                    "Trained new staff on opening routines",
                ],
            },
            {
                "company": "Uni Web Society",
                "bullets": [
                    "Built the society website with React",
                    "Ran weekly coding sessions for members",
                ],
            },
        ],
        "projects": [],
        "skills": [
            {"category": "Web", "items": ["React", "JavaScript", "HTML", "CSS"]}
        ],
    }
    master = (
        "\n".join(
            f"{e['company']}\n" + "\n".join(e["bullets"])
            for e in structured["experience"]
        )
        + "\nReact JavaScript HTML CSS"
    )
    letter = ap.CoverLetterParts(
        strongest_match="You ask for a junior who can ship interface work in React, and the society site I built is exactly that.",
        concrete_example=(
            "I built and maintained the Uni Web Society website in React, and I ran weekly coding sessions where "
            "members asked me about components and state. Explaining it to beginners made me clearer about my own "
            "code, and the site is still used by the society today. Keeping it running through exam weeks taught me "
            "to ship small changes often and to check each one before members see it."
        ),
        gaps_named=[
            "Gap: TypeScript on a team project. Prep: read through its handbook and port one small component."
        ],
        close="I would be glad to walk you through the site and talk about what I would build first on your team.",
    )
    content = ap.ApplyPackContent(
        ats_alignment_pct=0,
        ats_keywords_matched=["React", "JavaScript", "HTML", "CSS"],
        ats_keywords_missing=["TypeScript"],
        tailored_summary="Junior web developer who built and maintained a React site for a university society.",
        tailored_experience=[
            ap.TailoredRole(
                company="Uni Web Society",
                bullets=[
                    ap.TailoredBullet(
                        text="Built the society website with React",
                        has_real_metric=False,
                    ),
                    ap.TailoredBullet(
                        text="Ran weekly coding sessions for members",
                        has_real_metric=False,
                    ),
                ],
            ),
            ap.TailoredRole(
                company="Corner Cafe",
                bullets=[
                    ap.TailoredBullet(
                        text="Handled customer orders and the till",
                        has_real_metric=False,
                    ),
                    ap.TailoredBullet(
                        text="Trained new staff on opening routines",
                        has_real_metric=False,
                    ),
                ],
            ),
        ],
        cover_letter=letter,
        selected_skills=[
            ap.SelectedSkillGroup(
                category="Web", items=["React", "JavaScript", "HTML", "CSS"]
            )
        ],
    )
    return {
        "name": "junior",
        "master": master,
        "structured": structured,
        "content": content,
    }


CASES = [backend_case, junior_case]
