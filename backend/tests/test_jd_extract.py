"""Title and company read out of a pasted job: rules only, no model call."""

import pytest

from services.jd_extract import extract_fields


def test_headline_with_title_company_and_place():
    r = extract_fields(
        "Backend Developer, Northwind Billing, Dublin (hybrid)\n"
        "We are a small fintech building invoicing software."
    )
    assert (r["title"], r["company"], r["location"]) == (
        "Backend Developer",
        "Northwind Billing",
        "Dublin",
    )


@pytest.mark.parametrize(
    "headline,title,company",
    [
        ("Data Analyst - Brightside Apps", "Data Analyst", "Brightside Apps"),
        ("Data Analyst – Brightside Apps", "Data Analyst", "Brightside Apps"),
        (
            "Full Stack Engineer at Licorne Society",
            "Full Stack Engineer",
            "Licorne Society",
        ),
        ("QA Tester, Orbit Games, Cork", "QA Tester", "Orbit Games"),
    ],
)
def test_other_headline_shapes(headline, title, company):
    r = extract_fields(headline + "\nSome text about the work.")
    assert (r["title"], r["company"]) == (title, company)


def test_team_or_workplace_after_a_comma_is_not_a_company():
    assert (
        extract_fields("Senior Engineer, Platform Team\nBuild things.")["company"] == ""
    )
    r = extract_fields("Product Designer, Remote\nBuild things.")
    assert r["title"] == "Product Designer" and r["company"] == ""


def test_we_are_a_is_not_a_company():
    r = extract_fields("Software Engineer\nWe are a team that builds things")
    assert r["company"] == ""
    r = extract_fields("Software Engineer\nThey are looking for someone")
    assert r["company"] == ""


def test_real_company_sentence_still_found():
    r = extract_fields("Software Engineer\nNorthwind Labs is a payments company.")
    assert r["company"] == "Northwind Labs"


def test_labels_still_win():
    r = extract_fields("Job title: Backend Dev\nCompany: Acme Ltd\nLocation: Dublin")
    assert (r["title"], r["company"], r["location"]) == (
        "Backend Dev",
        "Acme Ltd",
        "Dublin",
    )


MALOMATIA = (
    "Full Stack Developer\nDoha, Qatar\n"
    "malomatia is a leading technology services company in Qatar.\n"
    "At malomatia you will build web portals. Python is a must. Python tests too.\n"
)


def test_a_company_that_writes_its_name_small_is_found():
    assert extract_fields(MALOMATIA)["company"] == "malomatia"


@pytest.mark.parametrize(
    "company, text, wanted",
    [
        # The post never names the saved company and says plainly who is hiring.
        ("Newline", MALOMATIA, "malomatia"),
        ("Newline", "Company: Acme Ltd\nBuild things.", "Acme Ltd"),
        ("", MALOMATIA, "malomatia"),
        # The post names the saved company, also when it is a board's short name.
        ("Newline", MALOMATIA + "Newline is our product.", "Newline"),
        ("acmelabs", "Acme Labs is a software company. Acme Labs hires.", "acmelabs"),
        ("Acme Labs Ltd", "Acme Labs is a software company.", "Acme Labs Ltd"),
        # No clear statement: a tool, a heading or "we" never replaces a company.
        ("Newline", "Kubernetes is a must. Kubernetes runs it all.", "Newline"),
        ("Newline", "About Benefits\nBenefits are the best. We pay well.", "Newline"),
        ("Newline", "We are a software company. Our Client is a bank.", "Newline"),
        ("Newline", "", "Newline"),
    ],
)
def test_the_letter_goes_to_the_company_the_post_names(company, text, wanted):
    from services.jd_extract import posting_company

    assert posting_company({"company": company, "full_text": text}) == wanted
