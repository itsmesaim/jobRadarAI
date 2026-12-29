"""#10 and #53: every Lever section is stored, and board text is clean with its line breaks.
Payloads are in the shape the public boards APIs send."""

import httpx
import pytest

from services import ats_boards_crawler as ats

LEVER = [
    {
        "text": "Backend Engineer",
        "hostedUrl": "https://jobs.lever.co/acme/1",
        "categories": {"location": "Dublin"},
        "createdAt": 1764583200000,
        "descriptionPlain": "About us\nWe build billing software.\n",
        "lists": [
            {
                "text": "Requirements:",
                "content": "<li>5+&nbsp;years <b>Python</b></li><li>Kubernetes &amp; Terraform</li>",
            },
            {
                "text": "What you'll do",
                "content": "<li>Own the invoicing API</li>",
            },
            {"text": "", "content": ""},
        ],
        "additionalPlain": "No visa sponsorship for this role.\nSalary: €90k",
        "salaryDescriptionPlain": "Bonus paid yearly.",
    }
]

# Greenhouse sends HTML escaped, so entities inside it arrive escaped twice.
GREENHOUSE = {
    "jobs": [
        {
            "title": "Researcher",
            "absolute_url": "https://boards.greenhouse.io/acme/jobs/2",
            "content": (
                "&lt;h2&gt;Research &amp;amp; Development&lt;/h2&gt;\n\n"
                "&lt;p&gt;5+&amp;nbsp;years with C++ &amp;amp; R. Teams of &amp;lt; 10.&lt;/p&gt;"
                "&lt;ul&gt;\n&lt;li&gt;&lt;span&gt;Publish&lt;/span&gt; results&lt;/li&gt;\n"
                "&lt;li&gt;Mentor&lt;br /&gt;juniors&lt;/li&gt;&lt;/ul&gt;"
                "&lt;div&gt;We don&amp;#39;t sponsor visas.&lt;/div&gt;"
            ),
        }
    ]
}


def _client(body):
    return httpx.AsyncClient(
        transport=httpx.MockTransport(lambda r: httpx.Response(200, json=body))
    )


@pytest.mark.anyio
async def test_lever_keeps_every_section_with_its_heading():
    async with _client(LEVER) as c:
        text = (await ats._fetch_lever(c, "acme"))[0]["full_text"]
    wanted = [
        "We build billing software.",
        "Requirements:\n- 5+ years Python\n- Kubernetes & Terraform",
        "What you'll do\n- Own the invoicing API",
        "No visa sponsorship for this role.\nSalary: €90k",
        "Bonus paid yearly.",
    ]
    positions = [text.find(part) for part in wanted]
    assert -1 not in positions and positions == sorted(positions), text


@pytest.mark.anyio
async def test_greenhouse_text_is_clean_and_keeps_its_line_breaks():
    async with _client(GREENHOUSE) as c:
        job = (await ats._fetch_greenhouse(c, "acme"))[0]
    assert job["full_text"].split("\n") == [
        "Research & Development",
        "",
        "5+ years with C++ & R. Teams of < 10.",
        "",
        "- Publish results",
        "- Mentor",
        "juniors",
        "",
        "We don't sponsor visas.",
    ]
    assert job["snippet"] == job["full_text"][:400]
