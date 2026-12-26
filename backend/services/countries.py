"""The countries a market card may be about. One list, used to check every new entry.

The frontend copy is `frontend/src/utils/countryList.ts`; `tests/test_countries.py` fails
if the two differ. "Remote" is not a country but is a valid card.
"""

from __future__ import annotations

REMOTE = "Remote"

COUNTRIES: tuple[str, ...] = (
    "Afghanistan", "Albania", "Algeria", "Andorra", "Angola", "Antigua and Barbuda",
    "Argentina", "Armenia", "Australia", "Austria", "Azerbaijan", "Bahamas", "Bahrain",
    "Bangladesh", "Barbados", "Belarus", "Belgium", "Belize", "Benin", "Bhutan",
    "Bolivia", "Bosnia and Herzegovina", "Botswana", "Brazil", "Brunei", "Bulgaria",
    "Burkina Faso", "Burundi", "Cambodia", "Cameroon", "Canada", "Cape Verde",
    "Central African Republic", "Chad", "Chile", "China", "Colombia", "Comoros",
    "Congo", "Costa Rica", "Croatia", "Cuba", "Cyprus", "Czech Republic",
    "Democratic Republic of the Congo", "Denmark", "Djibouti", "Dominica",
    "Dominican Republic", "Ecuador", "Egypt", "El Salvador", "Equatorial Guinea",
    "Eritrea", "Estonia", "Eswatini", "Ethiopia", "Fiji", "Finland", "France", "Gabon",
    "Gambia", "Georgia", "Germany", "Ghana", "Greece", "Grenada", "Guatemala", "Guinea",
    "Guinea-Bissau", "Guyana", "Haiti", "Honduras", "Hong Kong", "Hungary", "Iceland",
    "India", "Indonesia", "Iran", "Iraq", "Ireland", "Israel", "Italy", "Ivory Coast",
    "Jamaica", "Japan", "Jordan", "Kazakhstan", "Kenya", "Kiribati", "Kosovo", "Kuwait",
    "Kyrgyzstan", "Laos", "Latvia", "Lebanon", "Lesotho", "Liberia", "Libya",
    "Liechtenstein", "Lithuania", "Luxembourg", "Macau", "Madagascar", "Malawi",
    "Malaysia", "Maldives", "Mali", "Malta", "Marshall Islands", "Mauritania",
    "Mauritius", "Mexico", "Micronesia", "Moldova", "Monaco", "Mongolia", "Montenegro",
    "Morocco", "Mozambique", "Myanmar", "Namibia", "Nauru", "Nepal", "Netherlands",
    "New Zealand", "Nicaragua", "Niger", "Nigeria", "North Korea", "North Macedonia",
    "Norway", "Oman", "Pakistan", "Palau", "Palestine", "Panama", "Papua New Guinea",
    "Paraguay", "Peru", "Philippines", "Poland", "Portugal", "Puerto Rico", "Qatar",
    "Romania", "Russia", "Rwanda", "Saint Kitts and Nevis", "Saint Lucia",
    "Saint Vincent and the Grenadines", "Samoa", "San Marino", "Sao Tome and Principe",
    "Saudi Arabia", "Senegal", "Serbia", "Seychelles", "Sierra Leone", "Singapore",
    "Slovakia", "Slovenia", "Solomon Islands", "Somalia", "South Africa", "South Korea",
    "South Sudan", "Spain", "Sri Lanka", "Sudan", "Suriname", "Sweden", "Switzerland",
    "Syria", "Taiwan", "Tajikistan", "Tanzania", "Thailand", "Timor-Leste", "Togo",
    "Tonga", "Trinidad and Tobago", "Tunisia", "Turkey", "Turkmenistan", "Tuvalu",
    "Uganda", "Ukraine", "United Arab Emirates", "United Kingdom", "United States",
    "Uruguay", "Uzbekistan", "Vanuatu", "Vatican City", "Venezuela", "Vietnam", "Yemen",
    "Zambia", "Zimbabwe",
)  # fmt: skip

# Other spellings people type. Lower case.
ALIASES = {
    "uk": "United Kingdom", "u.k.": "United Kingdom", "great britain": "United Kingdom",
    "britain": "United Kingdom", "england": "United Kingdom", "scotland": "United Kingdom",
    "wales": "United Kingdom", "northern ireland": "United Kingdom",
    "usa": "United States", "us": "United States", "u.s.": "United States",
    "u.s.a.": "United States", "america": "United States",
    "united states of america": "United States",
    "uae": "United Arab Emirates", "emirates": "United Arab Emirates",
    "saudi": "Saudi Arabia", "ksa": "Saudi Arabia", "saudi arab": "Saudi Arabia",
    "holland": "Netherlands", "the netherlands": "Netherlands",
    "deutschland": "Germany", "republic of ireland": "Ireland", "eire": "Ireland",
    "czechia": "Czech Republic", "turkiye": "Turkey", "t\u00fcrkiye": "Turkey",
    "korea": "South Korea", "republic of korea": "South Korea",
    "russian federation": "Russia", "burma": "Myanmar", "swaziland": "Eswatini",
    "cote d'ivoire": "Ivory Coast", "c\u00f4te d'ivoire": "Ivory Coast",
    "cabo verde": "Cape Verde", "east timor": "Timor-Leste",
    "vatican": "Vatican City", "holy see": "Vatican City",
    "drc": "Democratic Republic of the Congo", "dr congo": "Democratic Republic of the Congo",
    "republic of the congo": "Congo", "congo-brazzaville": "Congo",
    "macedonia": "North Macedonia", "viet nam": "Vietnam", "uk and ireland": "United Kingdom",
}  # fmt: skip

_BY_LOWER = {c.lower(): c for c in COUNTRIES}


def canonical_country(text: str) -> str | None:
    """The list's spelling of a country (or "Remote"), or None when it is not one."""
    key = " ".join((text or "").split()).lower()
    if key == REMOTE.lower():
        return REMOTE
    return _BY_LOWER.get(key) or ALIASES.get(key)


def suggest_country(text: str) -> str | None:
    """A single likely country for a mistyped one ("Saudi Arab"), or None."""
    key = " ".join((text or "").split()).lower()
    if len(key) < 4 or canonical_country(key):
        return None
    hits = {c for lower, c in _BY_LOWER.items() if lower.startswith(key)}
    return hits.pop() if len(hits) == 1 else None
