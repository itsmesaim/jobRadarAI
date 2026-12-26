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
  [...new Set(text.split(",").map((c) => c.trim()))].filter(Boolean).slice(0, MAX_CITIES);

/** Empty or zero means "not given", never 0. */
export const parseSalary = (text: string): number | null => {
  const n = Math.floor(Number(text));
  return n > 0 ? n : null;
};

/** The server refuses an amount without its currency and period. */
export const marketsError = (markets: Market[]): string | null => {
  const bad = markets.find((m) => m.salary_amount && (!m.salary_currency || !m.salary_period));
  return bad ? `${bad.country}: pick the salary currency and per year or per month.` : null;
};
