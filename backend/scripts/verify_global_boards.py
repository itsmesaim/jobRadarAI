"""Build data/global_boards.json: keep only real company boards that have developer jobs open.

    cd backend
    uv run python scripts/verify_global_boards.py            # live fetch, writes the file
    uv run python scripts/verify_global_boards.py --dry-run  # only prints

Every candidate below is a guess to be CHECKED, never trusted: it is kept only when
`check_board` says it exists and a live fetch finds open developer jobs. The report shows the
developer jobs per country, so you can see what each region really gets. Makes public,
keyless requests to the job board APIs only. Run again to refresh the counts.
"""

import argparse
import asyncio
import json
import os
import re
import sys
from collections import Counter
from datetime import date

import httpx

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from services import ats_boards_crawler as ats  # noqa: E402
from services.countries import canonical_country  # noqa: E402
from services.markets import _US_STATES, split_location  # noqa: E402

# (board, company, region). Regions: eu (Ireland, UK, Europe), na, in, me, apac, remote.
CANDIDATES = [
    # Europe, Ireland and UK
    ("greenhouse:stripe", "Stripe", "eu"), ("greenhouse:intercom", "Intercom", "eu"),
    ("greenhouse:monzo", "Monzo", "eu"), ("greenhouse:checkoutcom", "Checkout.com", "eu"),
    ("greenhouse:adyen", "Adyen", "eu"), ("greenhouse:trustpilot", "Trustpilot", "eu"),
    ("greenhouse:contentful", "Contentful", "eu"), ("greenhouse:n26", "N26", "eu"),
    ("greenhouse:sumup", "SumUp", "eu"), ("greenhouse:celonis", "Celonis", "eu"),
    ("greenhouse:deliveryhero", "Delivery Hero", "eu"), ("greenhouse:gocardless", "GoCardless", "eu"),
    ("greenhouse:mollie", "Mollie", "eu"), ("greenhouse:bitpanda", "Bitpanda", "eu"),
    ("greenhouse:thoughtworks", "Thoughtworks", "eu"), ("greenhouse:miro", "Miro", "eu"),
    ("greenhouse:personio", "Personio", "eu"), ("greenhouse:hubspot", "HubSpot", "eu"),
    ("greenhouse:elastic", "Elastic", "eu"), ("greenhouse:cloudflare", "Cloudflare", "eu"),
    ("greenhouse:datadog", "Datadog", "eu"), ("greenhouse:twilio", "Twilio", "eu"),
    ("greenhouse:okta", "Okta", "eu"), ("greenhouse:workhuman", "Workhuman", "eu"),
    ("lever:spotify", "Spotify", "eu"), ("lever:mistral", "Mistral AI", "eu"),
    ("lever:wayflyer", "Wayflyer", "eu"), ("lever:flipdish", "Flipdish", "eu"),
    ("lever:pleo", "Pleo", "eu"), ("lever:palantir", "Palantir", "eu"),
    ("ashby:tines", "Tines", "eu"), ("ashby:synthesia", "Synthesia", "eu"),
    ("ashby:cohere", "Cohere", "eu"), ("ashby:elevenlabs", "ElevenLabs", "eu"),
    ("ashby:lovable", "Lovable", "eu"), ("ashby:n8n", "n8n", "eu"),
    # North America
    ("greenhouse:airbnb", "Airbnb", "na"), ("greenhouse:dropbox", "Dropbox", "na"),
    ("greenhouse:coinbase", "Coinbase", "na"), ("greenhouse:robinhood", "Robinhood", "na"),
    ("greenhouse:instacart", "Instacart", "na"), ("greenhouse:lyft", "Lyft", "na"),
    ("greenhouse:pinterest", "Pinterest", "na"), ("greenhouse:reddit", "Reddit", "na"),
    ("greenhouse:asana", "Asana", "na"), ("greenhouse:databricks", "Databricks", "na"),
    ("greenhouse:anthropic", "Anthropic", "na"), ("greenhouse:samsara", "Samsara", "na"),
    ("greenhouse:brex", "Brex", "na"), ("greenhouse:gusto", "Gusto", "na"),
    ("greenhouse:figma", "Figma", "na"), ("greenhouse:discord", "Discord", "na"),
    ("greenhouse:mongodb", "MongoDB", "na"), ("greenhouse:duolingo", "Duolingo", "na"),
    ("greenhouse:carta", "Carta", "na"), ("greenhouse:chime", "Chime", "na"),
    ("greenhouse:toast", "Toast", "na"), ("greenhouse:flexport", "Flexport", "na"),
    ("greenhouse:pagerduty", "PagerDuty", "na"), ("greenhouse:newrelic", "New Relic", "na"),
    ("lever:plaid", "Plaid", "na"), ("lever:wealthsimple", "Wealthsimple", "na"),
    ("ashby:ramp", "Ramp", "na"), ("ashby:notion", "Notion", "na"),
    ("ashby:openai", "OpenAI", "na"), ("ashby:linear", "Linear", "na"),
    # India
    ("greenhouse:razorpaysoftwareprivatelimited", "Razorpay", "in"),
    ("greenhouse:postman", "Postman", "in"), ("greenhouse:browserstack", "BrowserStack", "in"),
    ("greenhouse:druva", "Druva", "in"), ("greenhouse:freshworks", "Freshworks", "in"),
    ("greenhouse:phonepe", "PhonePe", "in"), ("greenhouse:groww", "Groww", "in"),
    ("greenhouse:sharechat", "ShareChat", "in"), ("greenhouse:zeta", "Zeta", "in"),
    ("greenhouse:swiggy", "Swiggy", "in"), ("greenhouse:upgrad", "upGrad", "in"),
    ("lever:cred", "CRED", "in"), ("lever:meesho", "Meesho", "in"),
    ("lever:groww", "Groww", "in"), ("lever:sharechat", "ShareChat", "in"),
    ("lever:zeta", "Zeta", "in"), ("lever:upgrad", "upGrad", "in"),
    ("lever:paytm", "Paytm", "in"), ("lever:sliceit", "slice", "in"),
    ("lever:dream11", "Dream11", "in"), ("lever:unacademy", "Unacademy", "in"),
    # Middle East
    ("greenhouse:careem", "Careem", "me"), ("greenhouse:tabby", "Tabby", "me"),
    ("greenhouse:propertyfinder", "Property Finder", "me"), ("greenhouse:noon", "noon", "me"),
    ("greenhouse:talabat", "talabat", "me"), ("greenhouse:swvl", "Swvl", "me"),
    ("lever:careem", "Careem", "me"), ("lever:tabby", "Tabby", "me"),
    ("lever:anghami", "Anghami", "me"), ("lever:dubizzle", "Dubizzle", "me"),
    ("lever:kitopi", "Kitopi", "me"), ("lever:propertyfinder", "Property Finder", "me"),
    ("ashby:tabby", "Tabby", "me"), ("ashby:careem", "Careem", "me"),
    # Asia-Pacific
    ("greenhouse:airwallex", "Airwallex", "apac"), ("greenhouse:shopback", "ShopBack", "apac"),
    ("greenhouse:nium", "Nium", "apac"), ("greenhouse:cultureamp", "Culture Amp", "apac"),
    ("greenhouse:safetyculture", "SafetyCulture", "apac"), ("greenhouse:xendit", "Xendit", "apac"),
    ("greenhouse:canva", "Canva", "apac"), ("greenhouse:grab", "Grab", "apac"),
    ("lever:carousell", "Carousell", "apac"), ("lever:atlassian", "Atlassian", "apac"),
    ("lever:thoughtmachine", "Thought Machine", "apac"),
    ("greenhouse:linktree", "Linktree", "apac"), ("greenhouse:employmenthero", "Employment Hero", "apac"),
    ("ashby:zeller", "Zeller", "apac"), ("ashby:airwallex", "Airwallex", "apac"),
    # Remote first
    ("greenhouse:gitlab", "GitLab", "remote"), ("greenhouse:vercel", "Vercel", "remote"),
    ("greenhouse:netlify", "Netlify", "remote"), ("greenhouse:sourcegraph", "Sourcegraph", "remote"),
    ("greenhouse:grafanalabs", "Grafana Labs", "remote"), ("greenhouse:hotjar", "Hotjar", "remote"),
    ("greenhouse:canonical", "Canonical", "remote"), ("greenhouse:remotecom", "Remote", "remote"),
    ("greenhouse:buffer", "Buffer", "remote"), ("greenhouse:zapier", "Zapier", "remote"),
    ("greenhouse:automattic", "Automattic", "remote"), ("greenhouse:toggl", "Toggl", "remote"),
    ("ashby:deel", "Deel", "remote"), ("ashby:supabase", "Supabase", "remote"),
    ("ashby:posthog", "PostHog", "remote"), ("ashby:replit", "Replit", "remote"),
    ("ashby:zapier", "Zapier", "remote"), ("ashby:doist", "Doist", "remote"),
    # Second round of candidates
    ("greenhouse:wolt", "Wolt", "eu"), ("greenhouse:klarna", "Klarna", "eu"),
    ("greenhouse:getyourguide", "GetYourGuide", "eu"), ("greenhouse:typeform", "Typeform", "eu"),
    ("greenhouse:bitrise", "Bitrise", "eu"), ("greenhouse:backbase", "Backbase", "eu"),
    ("greenhouse:bunq", "bunq", "eu"), ("greenhouse:truelayer", "TrueLayer", "eu"),
    ("greenhouse:onfido", "Onfido", "eu"), ("greenhouse:form3", "Form3", "eu"),
    ("greenhouse:tide", "Tide", "eu"), ("greenhouse:paddle", "Paddle", "eu"),
    ("greenhouse:docker", "Docker", "eu"), ("greenhouse:vinted", "Vinted", "eu"),
    ("greenhouse:fenergo", "Fenergo", "eu"), ("greenhouse:teamwork", "Teamwork", "eu"),
    ("greenhouse:zendesk", "Zendesk", "eu"), ("greenhouse:revolut", "Revolut", "eu"),
    ("greenhouse:taxfix", "Taxfix", "eu"), ("greenhouse:messagebird", "MessageBird", "eu"),
    ("lever:wise", "Wise", "eu"), ("lever:bolt", "Bolt", "eu"), ("lever:deliveroo", "Deliveroo", "eu"),
    ("lever:improbable", "Improbable", "eu"), ("lever:darktrace", "Darktrace", "eu"),
    ("lever:fenergo", "Fenergo", "eu"), ("lever:klarna", "Klarna", "eu"),
    ("ashby:ocadotechnology", "Ocado Technology", "eu"), ("ashby:snyk", "Snyk", "eu"),
    ("ashby:wayflyer", "Wayflyer", "eu"), ("ashby:cleo", "Cleo", "eu"),
    ("greenhouse:snowflake", "Snowflake", "na"), ("greenhouse:confluent", "Confluent", "na"),
    ("greenhouse:hashicorp", "HashiCorp", "na"), ("greenhouse:sentry", "Sentry", "na"),
    ("greenhouse:twitch", "Twitch", "na"), ("greenhouse:squarespace", "Squarespace", "na"),
    ("greenhouse:peloton", "Peloton", "na"), ("greenhouse:sofi", "SoFi", "na"),
    ("greenhouse:webflow", "Webflow", "na"), ("greenhouse:segment", "Segment", "na"),
    ("greenhouse:launchdarkly", "LaunchDarkly", "na"), ("greenhouse:fastly", "Fastly", "na"),
    ("greenhouse:benchling", "Benchling", "na"), ("greenhouse:retool", "Retool", "na"),
    ("greenhouse:scaleai", "Scale AI", "na"), ("greenhouse:waymo", "Waymo", "na"),
    ("lever:shopify", "Shopify", "na"), ("lever:netflix", "Netflix", "na"),
    ("ashby:vanta", "Vanta", "na"), ("ashby:mercury", "Mercury", "na"),
    ("ashby:clay", "Clay", "na"), ("ashby:hightouch", "Hightouch", "na"),
    ("lever:juspay", "Juspay", "in"), ("lever:zetwerk", "Zetwerk", "in"),
    ("lever:udaan", "Udaan", "in"), ("lever:khatabook", "Khatabook", "in"),
    ("lever:clevertap", "CleverTap", "in"), ("lever:mindtickle", "Mindtickle", "in"),
    ("lever:whatfix", "Whatfix", "in"), ("lever:icertis", "Icertis", "in"),
    ("lever:zenoti", "Zenoti", "in"), ("lever:chargebee", "Chargebee", "in"),
    ("lever:navi", "Navi", "in"), ("lever:turing", "Turing", "in"),
    ("greenhouse:uniphore", "Uniphore", "in"), ("greenhouse:innovaccer", "Innovaccer", "in"),
    ("greenhouse:sprinklr", "Sprinklr", "in"), ("greenhouse:hasura", "Hasura", "in"),
    ("greenhouse:moengage", "MoEngage", "in"), ("greenhouse:chargebee", "Chargebee", "in"),
    ("greenhouse:zscaler", "Zscaler", "in"), ("greenhouse:nutanix", "Nutanix", "in"),
    ("greenhouse:arcesium", "Arcesium", "in"), ("greenhouse:tekion", "Tekion", "in"),
    ("greenhouse:thoughtspot", "ThoughtSpot", "in"), ("greenhouse:cleartax", "ClearTax", "in"),
    ("ashby:sarvam", "Sarvam AI", "in"), ("ashby:groww", "Groww", "in"),
    ("lever:tamara", "Tamara", "me"), ("lever:foodics", "Foodics", "me"),
    ("lever:lean", "Lean Technologies", "me"), ("lever:salla", "Salla", "me"),
    ("lever:ziina", "Ziina", "me"), ("lever:sary", "Sary", "me"),
    ("greenhouse:tamara", "Tamara", "me"), ("greenhouse:foodics", "Foodics", "me"),
    ("greenhouse:leantechnologies", "Lean Technologies", "me"), ("greenhouse:bayut", "Bayut", "me"),
    ("greenhouse:fetchr", "Fetchr", "me"), ("greenhouse:hala", "Hala", "me"),
    ("greenhouse:rokt", "Rokt", "apac"), ("greenhouse:immutable", "Immutable", "apac"),
    ("greenhouse:tyro", "Tyro", "apac"), ("greenhouse:deputy", "Deputy", "apac"),
    ("greenhouse:afterpay", "Afterpay", "apac"), ("greenhouse:block", "Block", "apac"),
    ("greenhouse:gojek", "Gojek", "apac"), ("greenhouse:razer", "Razer", "apac"),
    ("greenhouse:binance", "Binance", "apac"), ("greenhouse:bigo", "Bigo", "apac"),
    ("lever:tyro", "Tyro", "apac"), ("lever:deputy", "Deputy", "apac"),
    ("lever:gojek", "Gojek", "apac"), ("lever:kredivo", "Kredivo", "apac"),
    ("lever:grab", "Grab", "apac"), ("lever:canva", "Canva", "apac"),
    ("ashby:canva", "Canva", "apac"), ("ashby:atlassian", "Atlassian", "apac"),
    ("greenhouse:mattermost", "Mattermost", "remote"), ("greenhouse:duckduckgo", "DuckDuckGo", "remote"),
    ("greenhouse:ghost", "Ghost", "remote"), ("greenhouse:elastic", "Elastic", "remote"),
    ("greenhouse:wikimedia", "Wikimedia", "remote"), ("greenhouse:cockroachlabs", "Cockroach Labs", "remote"),
    ("greenhouse:fly", "Fly.io", "remote"), ("greenhouse:planetscale", "PlanetScale", "remote"),
    ("ashby:temporal", "Temporal", "remote"), ("ashby:turso", "Turso", "remote"),
    ("ashby:resend", "Resend", "remote"), ("ashby:render", "Render", "remote"),
    ("ashby:neon", "Neon", "remote"), ("ashby:mintlify", "Mintlify", "remote"),
]  # fmt: skip

# Region quotas for the final list (about 50 in all). A region with fewer real boards just has fewer.
QUOTA = {"eu": 16, "na": 12, "in": 8, "me": 4, "apac": 6, "remote": 8}
_DEV = re.compile(
    r"\b(software|developer|engineer|swe|sde|backend|back-end|frontend|front-end|full[\s-]?stack|"
    r"devops|sre|machine learning|ml|data engineer|platform|mobile|ios|android)\b",
    re.I,
)
_NOT_DEV = re.compile(
    r"\b(sales|account|customer|support|success|solutions|recruit|marketing|"
    r"manager|director|legal|finance|people|talent|partner)\b",
    re.I,
)
_US = {  # state codes in "Austin, TX"
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN", "IA",
    "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV", "NH", "NJ",
    "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN", "TX", "UT", "VT",
    "VA", "WA", "WV", "WI", "WY", "DC",
}  # fmt: skip


def is_dev(title: str) -> bool:
    return bool(_DEV.search(title)) and not _NOT_DEV.search(title)


def country_of(location: str) -> str:
    """Best guess at the country of a board's location text, for this report only."""
    where = (location or "").strip()
    if not where:
        return "Unspecified"
    if "remote" in where.lower() and "," not in where:
        return "Remote"
    for part in re.split(r"[;|/]|\bor\b", where):
        found = canonical_country(split_location(part)[0])
        if found:
            return found
        tokens = [t.strip() for t in re.split(r"[,\-]", part) if t.strip()]
        for tok in reversed(tokens):
            found = canonical_country(tok)
            if found:
                return found
            if (
                tok.lower() in _US_STATES
                or re.fullmatch(r"D\.?C\.?", tok)
                or tok.upper() in _US
            ):
                return "United States"
    return "Other or unclear"


async def verify(
    entry: str, company: str, region: str, gate: asyncio.Semaphore
) -> dict | None:
    async with gate:
        ok, openings, message = await ats.check_board(entry)
        if not ok or not openings:
            return None
        parsed = ats.parse_ats_board(entry)
        try:
            async with httpx.AsyncClient(
                timeout=30, headers={"User-Agent": ats._USER_AGENT}
            ) as client:
                jobs = await ats._FETCHERS[parsed[0]](client, parsed[1])
        except Exception:
            return None
        dev = [j for j in jobs if is_dev(j.get("title") or "")]
        if not dev:
            return None
        row = {
            "board": entry,
            "company": company,
            "region": region,
            "openings": len(jobs),
            "developer_jobs": len(dev),
            "countries": dict(
                Counter(country_of(j.get("location") or "") for j in dev)
            ),
        }
        # Jobs with no readable place ("Hybrid") never pass a user's country filter.
        row["usable_jobs"] = row["developer_jobs"] - row["countries"].get(
            "Other or unclear", 0
        )
        return row


async def main(dry: bool) -> None:
    gate = asyncio.Semaphore(4)
    seen: dict[tuple[str, str], tuple] = {}
    for entry, company, region in CANDIDATES:
        seen.setdefault((entry, region), (entry, company, region))
    results = await asyncio.gather(*(verify(*c, gate) for c in seen.values()))
    real = [r for r in results if r]
    print(
        f"{len(real)} of {len(seen)} candidates are real boards with developer jobs\n"
    )
    # One board per company: the same company on two systems keeps the one with more dev jobs.
    best: dict[str, dict] = {}
    for r in real:
        if r["usable_jobs"] < 3:
            continue  # nothing a country filter could ever keep
        if (
            r["company"] not in best
            or r["usable_jobs"] > best[r["company"]]["usable_jobs"]
        ):
            best[r["company"]] = r
    keep: list[dict] = []
    for region, quota in QUOTA.items():
        pool = sorted(
            (r for r in best.values() if r["region"] == region),
            key=lambda r: -r["usable_jobs"],
        )
        keep += pool[:quota]
    for r in sorted(keep, key=lambda r: (r["region"], -r["developer_jobs"])):
        top = ", ".join(
            f"{c} {n}"
            for c, n in sorted(r["countries"].items(), key=lambda x: -x[1])[:4]
        )
        print(
            f"{r['region']:7} {r['board']:48} {r['company']:18} usable {r['usable_jobs']:4}/dev {r['developer_jobs']:4}/all {r['openings']:4}  {top}"
        )
    total = Counter()
    for r in keep:
        total.update(r["countries"])
    print(f"\nKept {len(keep)} boards. Developer jobs by country:")
    for c, n in total.most_common():
        print(f"  {c:28} {n}")
    if dry:
        return
    out = [
        {
            **{k: r[k] for k in ("board", "company")},
            "verified": date.today().isoformat(),
            "developer_jobs": r["developer_jobs"],
            "usable_jobs": r["usable_jobs"],
        }
        for r in sorted(keep, key=lambda r: (r["region"], r["company"]))
    ]
    ats.GLOBAL_BOARDS_FILE.write_text(json.dumps(out, indent=2) + "\n")
    print(f"\nWrote {ats.GLOBAL_BOARDS_FILE}")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--dry-run", action="store_true")
    asyncio.run(main(ap.parse_args().dry_run))
