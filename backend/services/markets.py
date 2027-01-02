"""Job markets: one card per country with its cities, sponsorship answer and salary.

Every "which card applies" decision lives here. Users saved before cards existed
get them built from the old flat fields when read, so nothing needs migrating.
"""

from __future__ import annotations

import re
from functools import lru_cache

from pydantic import BaseModel, Field, field_validator, model_validator

from services.countries import (
    ALIASES,
    COUNTRIES,
    canonical_country,
    country_from_source,
)
from services.places import in_english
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
        cities = [str(c).strip() for c in v or []]  # length: settings_limits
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
    text = in_english(location.replace("\u060c", ",")).strip()
    if text.lower() == "remote":
        return "Remote", ""
    written = _written_countries(text)
    for country, words in _COUNTRY_WORDS.items():
        names = _names(country)
        if not any(_has(text, w) for w in (*words, *names)):
            continue
        if written and country not in written:  # "London, Ontario" is not the UK
            if len(written) > 1:
                continue
            country = min(written)
            names = _names(country)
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


# Boards often write the city alone. Used only when the text holds nothing else that could
# be a place: "Cambridge MA", "Paris, Ontario" and "Porto Alegre" are somewhere else.
# ponytail: a short hand list; a city not in it is still dropped. Add rows as users report them.
_CITIES = {
    "australia": "perth, adelaide, canberra",
    "austria": "vienna, graz, linz",
    "belgium": "brussels, antwerp, ghent, leuven",
    "brazil": "s\u00e3o paulo, sao paulo, rio de janeiro",
    "canada": "ottawa, calgary, waterloo",
    "czech republic": "prague, brno",
    "denmark": "copenhagen, aarhus",
    "egypt": "cairo",
    "finland": "helsinki, espoo, tampere",
    "france": "paris, lyon, marseille, toulouse, nantes, lille, bordeaux, grenoble",
    "germany": "cologne, stuttgart, d\u00fcsseldorf, dusseldorf, leipzig, dresden, nuremberg",
    "greece": "athens, thessaloniki",
    "hungary": "budapest",
    "india": "gurugram, gurgaon, noida, kolkata, ahmedabad, kochi",
    "israel": "tel aviv",
    "italy": "milan, rome, turin, bologna",
    "japan": "tokyo, osaka",
    "norway": "oslo, bergen",
    "poland": "warsaw, krakow, krak\u00f3w, wroclaw, wroc\u0142aw, gdansk, gda\u0144sk, poznan",
    "portugal": "lisbon, porto, braga",
    "romania": "bucharest, cluj",
    "spain": "barcelona, madrid, valencia, seville, malaga, m\u00e1laga, bilbao",
    "sweden": "stockholm, gothenburg, malm\u00f6, malmo",
    "switzerland": "zurich, z\u00fcrich, geneva, basel, lausanne",
    "turkey": "istanbul, ankara",
    "united kingdom": "cambridge, oxford, bristol, leeds, birmingham, glasgow, reading",
}


def _cities_of(country: str) -> list[str]:
    return [c for c in _CITIES.get(_canon(country), "").split(", ") if c]


def _only_cities(where: str) -> bool:
    """Listed cities and words that name no place ("Lisbon / Paris (Hybrid)"), no more."""
    text = f" {_words(where)} "
    for country in _CITIES:
        for city in _cities_of(country):
            text = text.replace(f" {city} ", " ")
    return set(text.split()) <= _NO_PLACE


def _place_parts(job: dict) -> list[tuple[str, frozenset[str]]]:
    """Each place a job lists ("London / Toronto, ON" is two) and the countries it writes."""
    country = str(job.get("country") or "")
    country = country_from_source(country) or country
    parts = re.split(r"[;/|]", str(job.get("location") or ""))
    texts = [f"{p} {country}".strip() for p in parts]
    return [(t, _written_countries(t)) for t in texts]


def _in_place(parts: list, country: str, words: list[str]) -> bool:
    """One of these words, in a part that does not write another country, state or province."""
    want = _canon(country)
    return any(
        (not written or want in written or want == "remote")
        and any(_has(text, w) for w in words)
        for text, written in parts
    )


def job_in_country(job: dict, country: str) -> bool:
    """Does the job's own place say this country, by name, state, province or known city?"""
    want = _canon(country)
    parts = _place_parts(job)
    return any(written == {want} for _, written in parts) or _in_place(
        parts, want, [*_COUNTRY_WORDS.get(want, []), *_names(want)]
    )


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
    parts = _place_parts(job)
    # A named city beats a country word, and "Remote" only wins when nothing else does.
    places = sorted(cards, key=lambda c: c["country"] == "Remote")
    for card in places:
        if _in_place(parts, card["country"], card.get("cities") or []):
            return card
    for card in places:
        if job_in_country(job, card["country"]):
            return card
    if _only_cities(where) and not _named_countries(where):
        for card in places:
            if any(_has(where, city) for city in _cities_of(card["country"])):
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
# Provinces and states that share a city name with somewhere better known.
_PROVINCES = {
    "ontario": "Canada", "quebec": "Canada", "british columbia": "Canada",
    "alberta": "Canada", "manitoba": "Canada", "saskatchewan": "Canada",
    "nova scotia": "Canada", "new brunswick": "Canada", "newfoundland": "Canada",
    "prince edward island": "Canada", "yukon": "Canada", "nunavut": "Canada",
    "northwest territories": "Canada",
    "new south wales": "Australia", "queensland": "Australia", "tasmania": "Australia",
    "new england": "United States",
}  # fmt: skip
# NL, PE and SK are left out: they are also the Netherlands, Peru and Slovakia.
_CODES = {
    **dict.fromkeys(_US_CODES, "united states"),
    **dict.fromkeys("ON QC BC AB MB NS NB NU YT".split(), "canada"),
    **dict.fromkeys("NSW VIC QLD TAS ACT".split(), "australia"),
    "GB": "united kingdom",
    "IE": "ireland",
}
# A US state code that is also this country, or a state in it. Its known city decides.
_CODE_TWINS = {
    "CA": "canada",
    "DE": "germany",
    "IN": "india",
    "IL": "israel",
    "WA": "australia",
}
# US cities named after a province.
_US_CITY = re.compile(
    r"^\W*(?:ontario\W+(?:CA|california)|new brunswick\W+(?:NJ|new jersey))\b", re.I
)
# "ON" as its own part, after a comma ("ON N6A 1B7"), or last after a name ("London ON").
_CODE = re.compile(
    r"(?:^|[,;/|()\-])\s*([A-Z]{2,3})(?=\s*(?:$|[,;/|()\-]))"
    r"|,\s*([A-Z]{2,3})\b"
    r"|(?<=[a-z])\s+([A-Z]{2,3})(?=\s*(?:$|[,;/|()]|\d))"
)


def _code_countries(where: str, named: set[str]) -> set[str]:
    """The countries meant by state and province codes. `named`: those written in full."""
    found = {m.group(m.lastindex) for m in _CODE.finditer(where)} & set(_CODES)
    out = {_CODES[c] for c in found if c not in _CODE_TWINS}
    for code in found & set(_CODE_TWINS):
        twin = _CODE_TWINS[code]
        cities = [*_COUNTRY_WORDS.get(twin, []), *_cities_of(twin)]
        here = twin in named | out or any(_has(where, c) for c in cities)
        out.add(twin if here else "united states")
    return out


def names_other_country(location: str, card: dict) -> bool:
    """True when the location text names a country, state or province that is not the card's.

    "Dublin, Ohio" and "Dublin, OH, United States" both contain "Dublin", which a
    Dublin, Ireland card matches by city name alone. A named state or country that
    belongs somewhere else settles it. Used by the company-board gate only."""
    named = _written_countries(location)
    return bool(named) and _canon(card.get("country") or "") not in named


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
    return "united states" in _written_countries(location)


# Georgia is also a country. A code alone ("CA", "US") is never enough.
_US_NAMES = (_US_STATES | set(_COUNTRY_WORDS["united states"])) - {"georgia", "us"}


def surely_in_the_us(location: str) -> bool:
    """The US and nowhere else, as written. False whenever it could be another country."""
    if not in_the_us(location) or _written_countries(location) - {"united states"}:
        return False
    return any(_has(location, w) for w in _US_NAMES)


_EU = (
    "Austria, Belgium, Bulgaria, Croatia, Cyprus, Czech Republic, Denmark, Estonia, "
    "Finland, France, Germany, Greece, Hungary, Ireland, Italy, Latvia, Lithuania, "
    "Luxembourg, Malta, Netherlands, Poland, Portugal, Romania, Slovakia, Slovenia, "
    "Spain, Sweden"
)
_EUROPE = (
    _EU + ", Albania, Andorra, Belarus, Bosnia and Herzegovina, Iceland, Kosovo, "
    "Liechtenstein, Moldova, Monaco, Montenegro, North Macedonia, Norway, Russia, "
    "San Marino, Serbia, Switzerland, Ukraine, United Kingdom, Vatican City"
)
_MIDDLE_EAST = (
    "Bahrain, Iran, Iraq, Israel, Jordan, Kuwait, Lebanon, Oman, Palestine, Qatar, "
    "Saudi Arabia, Syria, Turkey, United Arab Emirates, Yemen"
)
_AFRICA = (
    "Algeria, Angola, Benin, Botswana, Burkina Faso, Burundi, Cameroon, Cape Verde, "
    "Central African Republic, Chad, Comoros, Congo, Democratic Republic of the Congo, "
    "Djibouti, Egypt, Equatorial Guinea, Eritrea, Eswatini, Ethiopia, Gabon, Gambia, "
    "Ghana, Guinea, Guinea-Bissau, Ivory Coast, Kenya, Lesotho, Liberia, Libya, "
    "Madagascar, Malawi, Mali, Mauritania, Mauritius, Morocco, Mozambique, Namibia, "
    "Niger, Nigeria, Rwanda, Sao Tome and Principe, Senegal, Seychelles, Sierra Leone, "
    "Somalia, South Africa, South Sudan, Sudan, Tanzania, Togo, Tunisia, Uganda, "
    "Zambia, Zimbabwe"
)
_SE_ASIA = (
    "Brunei, Cambodia, Indonesia, Laos, Malaysia, Myanmar, Philippines, Singapore, "
    "Thailand, Timor-Leste, Vietnam"
)
_ASIA = (
    _SE_ASIA + ", Afghanistan, Armenia, Azerbaijan, Bangladesh, Bhutan, China, "
    "Georgia, Hong Kong, India, Japan, Kazakhstan, Kyrgyzstan, Macau, Maldives, "
    "Mongolia, Nepal, North Korea, Pakistan, South Korea, Sri Lanka, Taiwan, "
    "Tajikistan, Turkmenistan, Uzbekistan"
)
_OCEANIA = (
    "Australia, Fiji, Kiribati, Marshall Islands, Micronesia, Nauru, New Zealand, "
    "Palau, Papua New Guinea, Samoa, Solomon Islands, Tonga, Tuvalu, Vanuatu"
)
_CARIBBEAN = (
    "Antigua and Barbuda, Bahamas, Barbados, Cuba, Dominica, Dominican Republic, "
    "Grenada, Haiti, Jamaica, Puerto Rico, Saint Kitts and Nevis, Saint Lucia, "
    "Saint Vincent and the Grenadines, Trinidad and Tobago"
)
_CENTRAL_AMERICA = (
    "Belize, Costa Rica, El Salvador, Guatemala, Honduras, Nicaragua, Panama"
)
_SOUTH_AMERICA = (
    "Argentina, Bolivia, Brazil, Chile, Colombia, Ecuador, Guyana, Paraguay, Peru, "
    "Suriname, Uruguay, Venezuela"
)
_LATAM = f"{_SOUTH_AMERICA}, {_CENTRAL_AMERICA}, Mexico, Cuba, Dominican Republic"
_NORTH_AMERICA = "United States, Canada, Mexico"
_AMERICAS = f"{_NORTH_AMERICA}, {_LATAM}, {_CARIBBEAN}"
_REGIONS = {
    "eu": _EU,
    "european union": _EU,
    "eea": _EU + ", Iceland, Liechtenstein, Norway",
    "europe": _EUROPE,
    "european": _EUROPE,
    "emea": f"{_EUROPE}, {_MIDDLE_EAST}, {_AFRICA}",
    "dach": "Germany, Austria, Switzerland",
    "nordics": "Denmark, Finland, Iceland, Norway, Sweden",
    "benelux": "Belgium, Netherlands, Luxembourg",
    "middle east": _MIDDLE_EAST,
    "mena": f"{_MIDDLE_EAST}, Algeria, Egypt, Libya, Morocco, Tunisia",
    "gcc": "Bahrain, Kuwait, Oman, Qatar, Saudi Arabia, United Arab Emirates",
    "gulf": "Bahrain, Kuwait, Oman, Qatar, Saudi Arabia, United Arab Emirates",
    "africa": _AFRICA,
    "asia": _ASIA,
    "southeast asia": _SE_ASIA,
    "south east asia": _SE_ASIA,
    "apac": f"{_ASIA}, {_OCEANIA}",
    "asia pacific": f"{_ASIA}, {_OCEANIA}",
    "oceania": _OCEANIA,
    "anz": "Australia, New Zealand",
    "caribbean": _CARIBBEAN,
    "central america": _CENTRAL_AMERICA,
    "south america": _SOUTH_AMERICA,
    "latin america": _LATAM,
    "latam": _LATAM,
    "north america": _NORTH_AMERICA,
    "americas": _AMERICAS,
}
_REMOTE_TEXT = re.compile(
    r"remote|anywhere|worldwide|\bglobal(?:ly)?\b|work[\s-]+from[\s-]+home|\bwfh\b",
    re.I,
)
# Words beside "Remote" that name no place. Anything else is read as a place we do not know.
_NO_PLACE = frozenset(
    "remote remotely fully full first only friendly ok possible optional available "
    "eligible anywhere worldwide world wide global globally international work working "
    "from home wfh based office virtual telecommute telework distributed hybrid flexible "
    "flexibility position job role team location locations country countries region any "
    "all other multiple various many the a an or and of to in on at within with is time "
    "part permanent contract temporary freelance hours hour hrs timezone timezones zone "
    "zones utc gmt cet cest eet est edt cst pst pt et bst ist gst".split()
)


def _words(text: str) -> str:
    return " ".join(re.findall(r"[^\W\d_]+", text.lower()))


def _phrases() -> list[tuple[str, frozenset[str]]]:
    """Every way a country or region is written, longest first."""
    out = {_words(c): frozenset([c]) for c in COUNTRIES}
    out |= {_words(a): frozenset([c]) for a, c in ALIASES.items()}
    out |= {
        _words(state): frozenset(["United States"])
        for state in _US_STATES - {"georgia"}
    }
    out |= {name: frozenset([country]) for name, country in _PROVINCES.items()}
    out |= {
        _words(name): frozenset(c.strip() for c in countries.split(","))
        for name, countries in _REGIONS.items()
    }
    return sorted(out.items(), key=lambda item: len(item[0]), reverse=True)


@lru_cache(maxsize=4096)
def _written_countries(where: str) -> frozenset[str]:
    """The countries a location names through a country, region, state or province."""
    where = in_english(where)
    if _US_CITY.search(where):
        return frozenset(["united states"])
    text = f" {_words(where)} "
    found: set[str] = set()
    for phrase, countries in _PHRASES:
        if f" {phrase} " in text:
            found |= countries
            text = text.replace(f" {phrase} ", " | ")
    named = {_canon(c) for c in found}
    return frozenset(named | _code_countries(where, named))


def _named_countries(where: str) -> set[str] | frozenset[str]:
    """The countries a location names. A city only counts when no country, region or state
    is written ("Dublin, Ohio" is not Ireland)."""
    return _written_countries(where) or {
        _canon(canonical_country(country) or country.title())
        for country, words in _COUNTRY_WORDS.items()
        if any(_has(where, w) for w in words)
    }


_SPELLING = {
    "united states": "US spelling (optimization, organization, color)",
    "canada": "Canadian spelling (optimization, organization, colour)",
    **dict.fromkeys(
        (
            "ireland",
            "united kingdom",
            "australia",
            "new zealand",
            "south africa",
            "india",
        ),
        "British spelling (optimisation, organisation, colour)",
    ),
}


def spelling_rule(job: dict) -> str:
    """One line for every prompt that writes CV or letter text."""
    styles = set()
    places = re.split(r"[/;|]|\bor\b", str(job.get("location") or ""))
    for place in (*places, str(job.get("country") or "")):
        styles |= {_SPELLING.get(c) for c in _named_countries(place)}
        if in_the_us(place):
            styles.add(_SPELLING["united states"])
    style = styles.pop() if len(styles) == 1 else None
    return f"LANGUAGE: write in English with {style or 'the spelling the CV uses'}, also when the posting or the CV is in another language."


def with_country(location: str, country: str) -> str:
    """ "Cambridge" and the source's own "United States" as "Cambridge, United States".
    Unchanged when the text already names a country, region or state."""
    if not location or not country or _written_countries(location):
        return location
    return f"{location}, {country}"


def location_ok(
    user: dict, location: str, country: str = "", remote: bool = False
) -> bool:
    """Is a found job somewhere an enabled card covers? `country` is the source's own
    answer. "Remote" that names a country or region needs an enabled country in it; with no
    place the source's `country` must be enabled, or with no country the Remote card. A town
    we do not know ("Remote - Porto") is refused unless the source names an enabled country:
    it is somewhere, and nothing says it is somewhere the user can work. No location at all
    needs the Remote card too, and no cards at all means no filter."""
    cards = markets_of(user)
    if not cards:
        return True
    on = [c for c in cards if c.get("active", True)]
    enabled = {_canon(c["country"]) for c in on}
    where = in_english(location or "").strip()
    remote = remote or bool(_REMOTE_TEXT.search(where))
    # The source's own country beats a city name: "Cambridge" in the US is not the UK.
    if country and (not remote or not _written_countries(where)):
        return _canon(country) in enabled
    if not remote and not where:
        return "remote" in enabled

    places = [c for c in on if c["country"] != "Remote"]
    card = market_for_job({"markets": places}, {"location": where})
    if card and not names_other_country(where, card):
        return True
    if not remote:
        return in_the_us(where) and "united states" in enabled

    named = _named_countries(where)
    if named:
        return bool(named & enabled)
    return "remote" in enabled and set(_words(where).split()) <= _NO_PLACE


def home_search(user: dict, searched: str, location: str, country: str) -> str:
    """The search a job belongs under: the one that found it, unless the job really is in
    another enabled country (then that country's, so rating uses the right work rights).
    """
    on = {"markets": [c for c in markets_of(user) if c.get("active", True)]}
    real = market_for_job(on, {"location": location, "country": country})
    found_by = market_for_job(on, {"search_location": searched})
    if real and found_by and real["country"] == found_by["country"]:
        return searched
    if real:
        return _search_strings(real)[0]
    return "Remote" if "remote" in in_english(location).lower() else searched


_PHRASES = _phrases()
