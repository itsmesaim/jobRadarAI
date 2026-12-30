import { LIMITS, tooLong } from "./limits";
import type { Market } from "../types";
import { COUNTRY_LIST } from "./countryList";

export const MAX_MARKETS = 8;
export const MAX_CITIES = 5;

export const COUNTRIES: readonly string[] = ["Remote", ...COUNTRY_LIST];

const KNOWN = new Map(COUNTRIES.map((c) => [c.toLowerCase(), c]));
/** The list's spelling of a country, or undefined when the text is not one ("Panvel"). */
export const knownCountry = (text: string): string | undefined =>
  KNOWN.get(text.trim().replace(/\s+/g, " ").toLowerCase());

/** One likely country for a mistyped one ("Saudi Arab" -> "Saudi Arabia"), or undefined. */
export function suggestCountry(text: string): string | undefined {
  const key = text.trim().toLowerCase();
  if (key.length < 4 || KNOWN.has(key)) return undefined;
  const hits = COUNTRY_LIST.filter((c) => c.toLowerCase().startsWith(key));
  return hits.length === 1 ? hits[0] : undefined;
}

/** Quick filters for the country picker. Names must be on the list (a test checks). */
export const REGIONS: Record<string, readonly string[]> = {
  Europe: [
    "Albania", "Andorra", "Austria", "Belarus", "Belgium", "Bosnia and Herzegovina",
    "Bulgaria", "Croatia", "Cyprus", "Czech Republic", "Denmark", "Estonia", "Finland",
    "France", "Germany", "Greece", "Hungary", "Iceland", "Ireland", "Italy", "Kosovo",
    "Latvia", "Liechtenstein", "Lithuania", "Luxembourg", "Malta", "Moldova", "Monaco",
    "Montenegro", "Netherlands", "North Macedonia", "Norway", "Poland", "Portugal",
    "Romania", "San Marino", "Serbia", "Slovakia", "Slovenia", "Spain", "Sweden",
    "Switzerland", "Ukraine", "United Kingdom", "Vatican City",
  ],
  GCC: ["Bahrain", "Kuwait", "Oman", "Qatar", "Saudi Arabia", "United Arab Emirates"],
  Americas: [
    "Antigua and Barbuda", "Argentina", "Bahamas", "Barbados", "Belize", "Bolivia", "Brazil",
    "Canada", "Chile", "Colombia", "Costa Rica", "Cuba", "Dominica", "Dominican Republic",
    "Ecuador", "El Salvador", "Grenada", "Guatemala", "Guyana", "Haiti", "Honduras",
    "Jamaica", "Mexico", "Nicaragua", "Panama", "Paraguay", "Peru", "Puerto Rico",
    "Saint Kitts and Nevis", "Saint Lucia", "Saint Vincent and the Grenadines", "Suriname",
    "Trinidad and Tobago", "United States", "Uruguay", "Venezuela",
  ],
}; // prettier-ignore

/** Countries from `list` not yet taken, as many as fit under the limit. */
export const addMarkets = (markets: Market[], list: readonly string[]): Market[] =>
  list.reduce(addMarket, markets);

export const addMarket = (markets: Market[], country: string): Market[] =>
  !country || markets.length >= MAX_MARKETS || markets.some((m) => m.country === country)
    ? markets
    : [
        ...markets,
        {
          country,
          cities: [],
          active: true,
          sponsorship: "",
          visa_type: "",
          salary_amount: null,
          salary_currency: "",
          salary_period: "",
        },
      ];

export const parseCities = (text: string): string[] =>
  [...new Set(text.split(/[,\n]/).map((c) => c.trim()))].filter(Boolean);

/** Empty or zero means "not given", never 0. */
export const parseSalary = (text: string): number | null => {
  const n = Math.floor(Number(text));
  return n > 0 ? n : null;
};

/** The server refuses an amount without its currency and period. */
export const marketsError = (markets: Market[]): string | null => {
  for (const m of markets) {
    if (m.cities.length > MAX_CITIES) return `${m.country}: up to ${MAX_CITIES} cities.`;
    const long =
      m.cities.map((c) => tooLong("City", c, LIMITS.city)).find(Boolean) ??
      tooLong("Visa or permit", m.visa_type ?? "", LIMITS.visa);
    if (long) return `${m.country}: ${long}`;
  }
  const bad = markets.find((m) => m.salary_amount && (!m.salary_currency || !m.salary_period));
  return bad ? `${bad.country}: pick the salary currency and per year or per month.` : null;
};
