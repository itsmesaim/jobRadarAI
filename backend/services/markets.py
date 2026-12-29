"""Job markets: one card per country with its cities, sponsorship answer and salary.

Every "which card applies" decision lives here. Users saved before cards existed
get them built from the old flat fields when read, so nothing needs migrating.
"""

from __future__ import annotations

import re

from pydantic import BaseModel, Field, field_validator, model_validator

from services.countries import canonical_country
from services.work_rights import _ALIAS, _COUNTRY_WORDS, _canon
from services.work_rights import has_word as _has

MAX_MARKETS = 8
MAX_CITIES = 5
MAX_VISA_TEXT = 120
SPONSORSHIP = ("", "not_needed", "needed", "complicated")
_FROM_LEGACY = {"yes": "not_needed", "no": "needed", "complicated": "complicated"}


class Market(BaseModel):
    country: str = Field(..., min_length=1, max_length=60)
    cities: list[str] = Field(default_factory=list, max_length=MAX_CITIES)
    active: bool = True
    sponsorship: str = ""
    visa_type: str = Field("", max_length=MAX_VISA_TEXT)
    salary_amount: int | None = Field(None, ge=1, le=1_000_000_000)
    salary_currency: str = ""
    salary_period: str = ""

    @field_validator("country", "visa_type", mode="before")
    @classmethod
    def _strip(cls, v):
        return str(v or "").strip()

    @field_validator("cities", mode="before")
    @classmethod
    def _clean_cities(cls, v):
        cities = [str(c).strip()[:60] for c in v or []]
        return list(dict.fromkeys(c for c in cities if c))

    @field_validator("sponsorship", mode="before")
    @classmethod
    def _known_answer(cls, v):
        v = str(v or "").strip().lower()
        return v if v in SPONSORSHIP else ""

    @model_validator(mode="after")
    def _salary_is_complete(self):
        if self.salary_amount is None:
            self.salary_currency = self.salary_period = ""
            return self
        self.salary_currency = self.salary_currency.strip().upper()
        if not re.fullmatch(r"[A-Z]{3}", self.salary_currency):
            raise ValueError("Pick the salary currency.")
        if self.salary_period not in ("year", "month"):
            raise ValueError("Say if the salary is per year or per month.")
        return self


def _names(country: str) -> list[str]:
    """The country's own name and its short forms (not its cities)."""
    want = _canon(country)
    return [want, *(a for a, full in _ALIAS.items() if full == want)]


def split_location(location: str) -> tuple[str, str]:
    """ "Dublin Ireland" -> ("Ireland", "Dublin"). Unknown places stay whole."""
    text = location.strip()
    if text.lower() == "remote":
        return "Remote", ""
    for country, words in _COUNTRY_WORDS.items():
        names = _names(country)
        if not any(_has(text, w) for w in (*words, *names)):
            continue
        city = text
        for name in sorted(names, key=len, reverse=True):
            city = re.sub(rf"\b{re.escape(name)}\b", "", city, flags=re.I)
        return country.title(), city.strip(" ,-")
    return text[:60], ""


def _from_legacy(user: dict) -> list[dict]:
    cards: dict[str, list[str]] = {}
    whole: set[str] = set()  # searched country-wide, which covers any city in it
    for raw in user.get("preferred_locations") or []:
        if not str(raw).strip():
            continue
        country, city = split_location(str(raw))
        cities = cards.setdefault(country, [])
        if not city:
            whole.add(country)
        elif city not in cities:
            cities.append(city)

    visa_country = _canon(user.get("visa_country") or "")
    answer = _FROM_LEGACY.get(
        str(user.get("can_work_without_sponsorship") or "").lower(), ""
    )
    rows = [(country, cities, True) for country, cities in cards.items()]
    # An answer about a country they do not search is kept on a switched-off card.
    if visa_country and (answer or user.get("visa_type")):
        if not any(_canon(country) == visa_country for country in cards):
            rows.insert(0, (visa_country.title(), [], False))

    # Text that is not a country ("Panvel") never becomes a card. dropped_from_legacy lists it.
    rows = [
        (canonical_country(c), cities, a)
        for c, cities, a in rows
        if canonical_country(c)
    ]
    out = []
    for country, cities, active in rows[:MAX_MARKETS]:
        # Work rights belong to a place, never to "Remote".
        applies = country != "Remote" and (
            not visa_country or _canon(country) == visa_country
        )
        out.append(
            Market(
                country=country,
                cities=[] if country in whole else cities[:MAX_CITIES],
                active=active,
                sponsorship=answer if applies else "",
                visa_type=(
                    str(user.get("visa_type") or "")[:MAX_VISA_TEXT] if applies else ""
                ),
            ).model_dump()
        )
    return out


def dropped_from_legacy(user: dict) -> list[str]:
    """Old locations that did not fit on the cards, so the screen can say so."""
    if user.get("markets") is not None:
        return []
    cards = {c["country"]: c["cities"] for c in _from_legacy(user)}
    out = []
    for raw in user.get("preferred_locations") or []:
        if not str(raw).strip():
            continue
        country, city = split_location(str(raw))
        cities = cards.get(country)
        # An empty city list searches the whole country, so nothing is lost there.
        if cities is None or (city and cities and city not in cities):
            out.append(str(raw).strip())
    return out


def markets_of(user: dict) -> list[dict]:
    saved = user.get("markets")
    return _from_legacy(user) if saved is None else saved


def _search_strings(card: dict) -> list[str]:
    country = card["country"]
    if country == "Remote":
        return ["Remote"]
    return [f"{city}, {country}" for city in card.get("cities") or []] or [country]


def search_locations(user: dict) -> list[str]:
    out = [
        s for c in markets_of(user) if c.get("active", True) for s in _search_strings(c)
    ]
    return list(dict.fromkeys(out))


def market_for_job(user: dict, job: dict | None) -> dict | None:
    """The card a job belongs to: the search that found it, else its location text."""
    if not job:
        return None
    cards = markets_of(user)
    searched = str(job.get("search_location") or "").strip().casefold()
    if searched:
        for card in cards:
            # A "Remote" search is worldwide: the job's own location decides first.
            if card["country"] != "Remote" and searched in (
                s.casefold() for s in _search_strings(card)
            ):
                return card

    where = " ".join(str(job.get(k) or "") for k in ("location", "country"))
    # A named city beats a country word, and "Remote" only wins when nothing else does.
    places = sorted(cards, key=lambda c: c["country"] == "Remote")
    for card in places:
        if any(_has(where, city) for city in card.get("cities") or []):
            return card
    for card in places:
        want = _canon(card["country"])
        words = [*_COUNTRY_WORDS.get(want, []), *_names(want)]
        if any(_has(where, w) for w in words):
            return card
    return (
        next((c for c in cards if c["country"] == "Remote"), None)
        if (searched == "remote")
        else None
    )


def work_market(user: dict, job: dict | None) -> dict | None:
    """The card whose work rights apply. "Remote" is not a place you have a visa for."""
    card = market_for_job(user, job)
    return None if card and card["country"] == "Remote" else card


def salary_text(market: dict | None) -> str:
    if not market or not market.get("salary_amount"):
        return ""
    return (
        f"{market['salary_amount']} {market['salary_currency']} "
        f"per {market['salary_period']}"
    )


_US_STATES = {
    "alabama", "alaska", "arizona", "arkansas", "california", "colorado", "connecticut",
    "delaware", "florida", "georgia", "hawaii", "idaho", "illinois", "indiana", "iowa",
    "kansas", "kentucky", "louisiana", "maine", "maryland", "massachusetts", "michigan",
    "minnesota", "mississippi", "missouri", "montana", "nebraska", "nevada",
    "new hampshire", "new jersey", "new mexico", "new york", "north carolina",
    "north dakota", "ohio", "oklahoma", "oregon", "pennsylvania", "rhode island",
    "south carolina", "south dakota", "tennessee", "texas", "utah", "vermont",
    "virginia", "washington", "west virginia", "wisconsin", "wyoming",
}  # fmt: skip
_US_CODES = {
    "AL", "AK", "AZ", "AR", "CA", "CO", "CT", "DE", "FL", "GA", "HI", "ID", "IL", "IN",
    "IA", "KS", "KY", "LA", "ME", "MD", "MA", "MI", "MN", "MS", "MO", "MT", "NE", "NV",
    "NH", "NJ", "NM", "NY", "NC", "ND", "OH", "OK", "OR", "PA", "RI", "SC", "SD", "TN",
    "TX", "UT", "VT", "VA", "WA", "WV", "WI", "WY", "DC",
}  # fmt: skip
_OTHER_COUNTRIES = {
    "united states": ["united states", "usa", "us"],
    "australia": ["australia"],
    "canada": ["canada"],
    "germany": ["germany"],
    "france": ["france"],
    "spain": ["spain"],
    "netherlands": ["netherlands"],
    "india": ["india"],
    "united kingdom": ["united kingdom", "uk", "england", "scotland", "wales"],
    "ireland": ["ireland", "ie"],
}  # fmt: skip


def names_other_country(location: str, card: dict) -> bool:
    """True when the location text names a country or US state that is not the card's.

    "Dublin, Ohio" and "Dublin, OH, United States" both contain "Dublin", which a
    Dublin, Ireland card matches by city name alone. A named state or country that
    belongs somewhere else settles it. Used by the company-board gate only."""
    want = _canon(card.get("country") or "")
    named: set[str] = set()
    if any(_has(location, st) for st in _US_STATES):
        named.add("united states")
    for part in re.split(r"[,/|]", location):
        if part.strip() in _US_CODES:  # "OH", "CA": only as its own comma part
            named.add("united states")
    for country, words in _OTHER_COUNTRIES.items():
        if any(_has(location, w) for w in words):
            named.add(country)
    named.discard("ireland") if want == "ireland" else None
    return bool(named) and want not in named


def in_the_us(location: str) -> bool:
    """ "Chicago, IL" or "Austin, Texas": a US state name or code, and no place that is
    clearly elsewhere ("Berlin, DE", "Toronto, CA")."""
    for country, words in _COUNTRY_WORDS.items():
        if country != "united states" and any(_has(location, w) for w in words):
            return False
    if _has(location, "tbilisi") or location.strip().lower() == "georgia":
        return False
    if any(_has(location, st) for st in _US_STATES):
        return True
    return any(part.strip() in _US_CODES for part in re.split(r"[,/|]", location))
