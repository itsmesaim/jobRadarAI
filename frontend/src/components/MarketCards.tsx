import { useState } from "react";
import { Trash2 } from "lucide-react";
import type { Market } from "../types";
import {
  addMarket,
  COUNTRIES,
  MAX_CITIES,
  MAX_MARKETS,
  parseCities,
  parseSalary,
} from "../utils/markets";

const CURRENCIES = ["EUR", "USD", "GBP", "INR", "AED", "SAR", "QAR", "CAD", "AUD", "SGD"];

const SPONSORSHIP = [
  ["not_needed", "No sponsorship needed"],
  ["needed", "I need sponsorship"],
  ["complicated", "It's complicated"],
] as const;

export function MarketCards({
  markets,
  onChange,
}: {
  markets: Market[];
  onChange: (markets: Market[]) => void;
}) {
  const [country, setCountry] = useState("");
  const set = (i: number, patch: Partial<Market>) =>
    onChange(markets.map((m, j) => (j === i ? { ...m, ...patch } : m)));
  const full = markets.length >= MAX_MARKETS;

  return (
    <div style={{ display: "grid", gap: "var(--space-3)" }}>
      {markets.map((m, i) => (
        <fieldset
          key={m.country}
          style={{
            border: "1px solid var(--border)",
            borderRadius: "var(--radius)",
            padding: "var(--space-3)",
            margin: 0,
            minWidth: 0,
          }}
        >
          <legend style={{ fontWeight: 600, padding: "0 6px" }}>{m.country}</legend>
          <div style={{ display: "flex", justifyContent: "space-between", gap: 8 }}>
            <label className="radio-pill">
              <input
                type="checkbox"
                checked={m.active}
                onChange={(e) => set(i, { active: e.target.checked })}
              />
              {m.active ? "Searching here" : "Switched off"}
            </label>
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={() => onChange(markets.filter((_, j) => j !== i))}
              aria-label={`Remove ${m.country}`}
            >
              <Trash2 size={13} /> Remove
            </button>
          </div>

          {m.country !== "Remote" && (
            <>
              <label className="label" htmlFor={`cities-${i}`}>
                Cities (comma separated, up to {MAX_CITIES}; empty searches the whole country)
              </label>
              <input
                id={`cities-${i}`}
                className="input"
                key={m.cities.join(",")}
                defaultValue={m.cities.join(", ")}
                onBlur={(e) => {
                  const cities = parseCities(e.target.value);
                  if (cities.join(",") !== m.cities.join(",")) set(i, { cities });
                }}
              />
            </>
          )}

          <label className="label" htmlFor={`salary-${i}`}>
            Expected salary here
          </label>
          <div style={{ display: "flex", flexWrap: "wrap", gap: 8, alignItems: "center" }}>
            <input
              id={`salary-${i}`}
              className="input"
              type="number"
              min={0}
              style={{ maxWidth: 140 }}
              value={m.salary_amount ?? ""}
              onChange={(e) => set(i, { salary_amount: parseSalary(e.target.value) })}
            />
            <select
              className="input"
              style={{ maxWidth: 130 }}
              aria-label={`${m.country} salary currency`}
              value={m.salary_currency}
              onChange={(e) => set(i, { salary_currency: e.target.value })}
            >
              <option value="">Currency</option>
              {CURRENCIES.map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
            <select
              className="input"
              style={{ maxWidth: 130 }}
              aria-label={`${m.country} salary period`}
              value={m.salary_period}
              onChange={(e) => set(i, { salary_period: e.target.value as Market["salary_period"] })}
            >
              <option value="">Per...</option>
              <option value="year">per year</option>
              <option value="month">per month</option>
            </select>
            {!m.salary_amount && <span className="settings-pick-empty">Salary not set</span>}
          </div>

          {m.country !== "Remote" && (
            <>
              <span className="label">Can you work there?</span>
              <div className="radio-row" role="radiogroup">
                {SPONSORSHIP.map(([value, label]) => (
                  <label key={value} className="radio-pill">
                    <input
                      type="radio"
                      name={`sponsorship-${i}`}
                      checked={m.sponsorship === value}
                      onChange={() => set(i, { sponsorship: value })}
                    />
                    {label}
                  </label>
                ))}
              </div>
              <label className="label" htmlFor={`visa-${i}`}>
                Visa or permit type (optional, can print on your CV)
              </label>
              <input
                id={`visa-${i}`}
                className="input"
                maxLength={120}
                placeholder="e.g. EU Blue Card"
                value={m.visa_type}
                onChange={(e) => set(i, { visa_type: e.target.value })}
              />
            </>
          )}
        </fieldset>
      ))}

      <div style={{ display: "flex", flexWrap: "wrap", gap: 8 }}>
        <select
          className="input"
          style={{ maxWidth: 240 }}
          aria-label="Country to add"
          value={country}
          onChange={(e) => setCountry(e.target.value)}
          disabled={full}
        >
          <option value="">Choose a country</option>
          {COUNTRIES.filter((c) => !markets.some((m) => m.country === c)).map((c) => (
            <option key={c}>{c}</option>
          ))}
        </select>
        <button
          type="button"
          className="btn btn-ghost"
          disabled={full || !country}
          onClick={() => {
            onChange(addMarket(markets, country));
            setCountry("");
          }}
        >
          Add country
        </button>
        {full && <span className="settings-pick-empty">Up to {MAX_MARKETS} countries.</span>}
      </div>
    </div>
  );
}
