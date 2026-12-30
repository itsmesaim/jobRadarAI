import { useState } from "react";
import { Trash2 } from "lucide-react";
import { CountryPicker } from "../../../components/CountryPicker";
import { askConfirm } from "../../../components/askConfirm";
import type { Market, UserPreferences } from "../../../types";
import {
  addMarket,
  addMarkets,
  COUNTRIES,
  knownCountry,
  MAX_CITIES,
  MAX_MARKETS,
  marketsError,
  parseCities,
  parseSalary,
  suggestCountry,
} from "../../../utils/markets";
import { isUnknownCountry, needsAnswer } from "../../../utils/profileCompleteness";
import { CharCount } from "../../../components/CharCount";
import { LIMITS, longField } from "../../../utils/limits";
import { EditableRow } from "../EditableRow";
import { usePrefs } from "../usePrefs";
import { errorText } from "../useRowDraft";

export const COUNTRY_FIELDS = [
  "markets",
  "locations_left_out",
  "use_salary_in_rating",
  "nationality",
  "visa_status",
  "work_authorization",
] as const satisfies readonly (keyof UserPreferences)[];

const CURRENCIES = ["EUR", "USD", "GBP", "INR", "AED", "SAR", "QAR", "CAD", "AUD", "SGD"];
export const ANSWERS = [
  ["not_needed", "No sponsorship needed", "I can already work here"],
  ["needed", "I need sponsorship", "Jobs that rule it out are rejected"],
  ["complicated", "It's complicated", "Those jobs are flagged for you to check"],
] as const;
const ANSWER_TEXT: Record<string, string> = {
  not_needed: "Can work without sponsorship",
  needed: "Needs sponsorship",
  complicated: "Work rights: complicated",
};

const money = (m: Market) =>
  m.salary_amount
    ? `${m.salary_amount.toLocaleString()} ${m.salary_currency} per ${m.salary_period}`
    : "";

/** One line for a country row. Says plainly when the work-rights answer is missing. */
export function marketSummary(m: Market): string {
  const parts = [
    m.active ? "Searching" : "Switched off",
    m.cities.length ? m.cities.join(", ") : "whole country",
    m.country === "Remote"
      ? ""
      : m.sponsorship
        ? ANSWER_TEXT[m.sponsorship]
        : "Work rights not answered",
    m.visa_type,
    money(m),
  ];
  return parts.filter(Boolean).join(" · ");
}

export const marketProblem = (m: Market) =>
  knownCountry(m.country) ? marketsError([m]) : "Pick a country from the list.";

/** Runs a remove and keeps the server's reason when it fails, so the row says why it stayed. */
function useRemove(onRemove: () => void | Promise<void>) {
  const [error, setError] = useState("");
  const remove = async () => {
    setError("");
    try {
      await onRemove();
    } catch (e) {
      setError(errorText(e));
    }
  };
  return {
    remove,
    failed: error ? (
      <p role="alert" className="s2-error">
        {error}
      </p>
    ) : null,
  };
}

/** Fix a saved card whose country is not on the list: pick the real one, or remove the card. */
function FixCountry({
  draft,
  update,
  taken,
  onRemove,
}: {
  draft: Market;
  update: (p: Partial<Market>) => void;
  taken: string[];
  onRemove: () => void;
}) {
  const suggestion = suggestCountry(draft.country);
  const { remove, failed } = useRemove(onRemove);
  return (
    <div className="s2-stack" style={{ maxWidth: "none" }}>
      {suggestion && !taken.includes(suggestion) && (
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={() => update({ country: suggestion })}
        >
          Did you mean {suggestion}?
        </button>
      )}
      <select
        className="input"
        aria-label="Correct country"
        value={knownCountry(draft.country) ?? ""}
        onChange={(e) => update({ country: e.target.value })}
        style={{ maxWidth: 260 }}
      >
        <option value="">Choose a country</option>
        {COUNTRIES.filter((c) => !taken.includes(c)).map((c) => (
          <option key={c}>{c}</option>
        ))}
      </select>
      <button type="button" className="btn btn-ghost btn-sm s2-remove" onClick={remove}>
        <Trash2 size={13} /> Remove {draft.country}
      </button>
      {failed}
    </div>
  );
}

function MarketEditor({
  draft,
  update,
  onRemove,
}: {
  draft: Market;
  update: (p: Partial<Market>) => void;
  onRemove: () => void;
}) {
  const remote = draft.country === "Remote";
  const { remove, failed } = useRemove(onRemove);
  return (
    <div className="s2-stack" style={{ maxWidth: "none" }}>
      <label className="s2-check">
        <input
          type="checkbox"
          checked={draft.active}
          onChange={(e) => update({ active: e.target.checked })}
        />
        Searching here (switch off to pause without losing the details)
      </label>
      {!remote && (
        <div role="radiogroup" aria-label={`Can you work in ${draft.country}?`}>
          <span className="s2-label">
            Can you work in {draft.country}?
            {!draft.sponsorship && <em className="mkt-todo">Please answer</em>}
          </span>
          {ANSWERS.map(([value, label, hint]) => (
            <label key={value} className="mkt-choice">
              <input
                type="radio"
                name={`sp-${draft.country}`}
                checked={draft.sponsorship === value}
                onChange={() => update({ sponsorship: value })}
              />
              <span>
                <strong>{label}</strong>
                <small>{hint}</small>
              </span>
            </label>
          ))}
          <label>
            <span className="s2-label">
              Visa or permit for {draft.country} (optional, can print on your CV)
            </span>
            <input
              className="input"
              placeholder="e.g. EU Blue Card"
              value={draft.visa_type}
              onChange={(e) => update({ visa_type: e.target.value })}
            />
            <CharCount value={draft.visa_type} max={LIMITS.visa} />
          </label>
        </div>
      )}
      <div>
        <span className="s2-label">Expected salary here</span>
        <div className="mkt-salary">
          <input
            className="input"
            type="number"
            min={0}
            aria-label={`${draft.country} salary`}
            placeholder="Amount"
            value={draft.salary_amount ?? ""}
            onChange={(e) => update({ salary_amount: parseSalary(e.target.value) })}
          />
          <select
            className="input"
            aria-label={`${draft.country} salary currency`}
            value={draft.salary_currency}
            onChange={(e) => update({ salary_currency: e.target.value })}
          >
            <option value="">Currency</option>
            {CURRENCIES.map((c) => (
              <option key={c}>{c}</option>
            ))}
          </select>
          <select
            className="input"
            aria-label={`${draft.country} salary period`}
            value={draft.salary_period}
            onChange={(e) => update({ salary_period: e.target.value as Market["salary_period"] })}
          >
            <option value="">Per...</option>
            <option value="year">per year</option>
            <option value="month">per month</option>
          </select>
        </div>
      </div>
      {!remote && (
        <label>
          <span className="s2-label">
            Cities (comma separated, up to {MAX_CITIES}; empty searches the whole country)
          </span>
          <input
            className="input"
            aria-label={`${draft.country} cities`}
            defaultValue={draft.cities.join(", ")}
            onChange={(e) => update({ cities: parseCities(e.target.value) })}
          />
        </label>
      )}
      <button type="button" className="btn btn-ghost btn-sm s2-remove" onClick={remove}>
        <Trash2 size={13} /> Remove {draft.country}
      </button>
      {failed}
    </div>
  );
}

export function CountriesSection() {
  const { prefs, saveRow, saveRowWith } = usePrefs();
  const [advanced, setAdvanced] = useState(false);
  if (!prefs) return <p className="s2-loading">Loading...</p>;
  const markets = prefs.markets ?? [];
  const full = markets.length >= MAX_MARKETS;
  const replace = (country: string, next: Market | null) => (fresh: UserPreferences) => ({
    markets: (fresh.markets ?? []).flatMap((m) =>
      m.country !== country ? [m] : next ? [next] : [],
    ),
  });
  return (
    <>
      <div className="s2-card">
        <h2>Countries and work rights</h2>
        {!!prefs.locations_left_out?.length && (
          <p className="s2-note" style={{ padding: "0 18px" }}>
            Not carried over (limit of {MAX_MARKETS} countries, {MAX_CITIES} cities each):{" "}
            {prefs.locations_left_out.join(", ")}. Add the ones you still want.
          </p>
        )}
        {markets.length === 0 && (
          <p className="s2-empty" style={{ padding: "8px 18px" }}>
            No country yet. Add one below.
          </p>
        )}
        {markets.filter(isUnknownCountry).map((m) => (
          <EditableRow
            key={m.country}
            id={`country-${m.country}`}
            label={m.country}
            hint="Not a country we recognise. It is ignored until you fix it"
            summary="Pick the right country, or remove this card"
            editLabel="Fix"
            source={m}
            validate={marketProblem}
            onSave={(d) => saveRowWith(replace(m.country, d))}
          >
            {({ draft, update }) => (
              <FixCountry
                draft={draft}
                update={update}
                taken={markets.filter((x) => x !== m).map((x) => x.country)}
                onRemove={async () => {
                  const yes = await askConfirm({
                    title: `Remove ${m.country}?`,
                    body: "This card is deleted.",
                    yes: "Remove",
                  });
                  if (yes) await saveRowWith(replace(m.country, null));
                }}
              />
            )}
          </EditableRow>
        ))}
        {markets
          .filter((m) => !isUnknownCountry(m))
          .map((m) => (
            <EditableRow
              key={m.country}
              id={`country-${m.country}`}
              tourId={m === markets.find((x) => !isUnknownCountry(x)) ? "markets" : undefined}
              label={m.country}
              hint={needsAnswer(m) ? "Please answer: can you work here?" : undefined}
              summary={marketSummary(m)}
              editLabel={needsAnswer(m) ? "Answer" : "Edit"}
              source={m}
              validate={marketProblem}
              onSave={(d) => saveRowWith(replace(m.country, d))}
            >
              {({ draft, update }) => (
                <MarketEditor
                  draft={draft}
                  update={update}
                  onRemove={async () => {
                    const yes = await askConfirm({
                      title: `Remove ${m.country}?`,
                      body: "Its work-rights answer, salary and cities are deleted. Switch it off instead to keep them.",
                      yes: "Remove",
                    });
                    if (yes) await saveRowWith(replace(m.country, null));
                  }}
                />
              )}
            </EditableRow>
          ))}
        <EditableRow
          id="add-country"
          label="Add a country"
          hint={full ? `Up to ${MAX_MARKETS} countries` : undefined}
          summary={full ? "Limit reached" : "Search somewhere new"}
          editLabel="Add"
          source={{ country: "" }}
          onSave={(d) =>
            saveRowWith((fresh) => ({ markets: addMarket(fresh.markets ?? [], d.country) }))
          }
        >
          {({ draft, update }) => (
            <CountryPicker
              taken={markets.map((m) => m.country)}
              value={draft.country}
              onChange={(country) => update({ country })}
              onAddMany={(list) =>
                saveRowWith((fresh) => ({ markets: addMarkets(fresh.markets ?? [], list) }))
              }
            />
          )}
        </EditableRow>

        <EditableRow
          id="salary-scoring"
          label="Pay in scoring"
          summary={prefs.use_salary_in_rating ? "Jobs that state lower pay score lower" : "Off"}
          source={{ use_salary_in_rating: !!prefs.use_salary_in_rating }}
          onSave={saveRow}
        >
          {({ draft, update }) => (
            <label className="s2-check">
              <input
                type="checkbox"
                checked={draft.use_salary_in_rating}
                onChange={(e) => update({ use_salary_in_rating: e.target.checked })}
              />
              Score jobs lower when they state pay below my salary for that country
            </label>
          )}
        </EditableRow>

        <EditableRow
          id="nationality"
          label="Nationality"
          hint="General background. Sponsorship is asked for each country above"
          summary={prefs.nationality || null}
          emptyText="Not set"
          source={{ nationality: prefs.nationality }}
          onSave={saveRow}
          validate={(draft) =>
            longField(
              draft,
              { nationality: prefs.nationality },
              { nationality: ["Nationality", LIMITS.nationality] },
            )
          }
        >
          {({ draft, update }) => (
            <div>
              <input
                className="input"
                aria-label="Nationality"
                placeholder="e.g. Indian"
                value={draft.nationality}
                onChange={(e) => update({ nationality: e.target.value })}
                style={{ maxWidth: 320 }}
              />
              <CharCount value={draft.nationality} max={LIMITS.nationality} />
            </div>
          )}
        </EditableRow>

        <button
          type="button"
          className="s2-adv"
          aria-expanded={advanced}
          onClick={() => setAdvanced((v) => !v)}
        >
          <span>Advanced</span>
          <span>Visa notes {advanced ? "\u25B4" : "\u25BE"}</span>
        </button>
        {advanced && (
          <EditableRow
            id="visa-notes"
            keepDraft
            label="Visa notes"
            hint="Optional, in your own words. Sent to the rater. Not required"
            summary={
              [prefs.visa_status, prefs.work_authorization].filter(Boolean).join(" · ") || null
            }
            emptyText="None"
            source={{
              visa_status: prefs.visa_status,
              work_authorization: prefs.work_authorization,
            }}
            onSave={saveRow}
          >
            {({ draft, update }) => (
              <div className="s2-stack">
                <label>
                  <span>Your current visa or permit</span>
                  <input
                    className="input"
                    value={draft.visa_status}
                    onChange={(e) => update({ visa_status: e.target.value })}
                  />
                </label>
                <label>
                  <span>Exceptions and timing</span>
                  <input
                    className="input"
                    value={draft.work_authorization}
                    onChange={(e) => update({ work_authorization: e.target.value })}
                  />
                </label>
              </div>
            )}
          </EditableRow>
        )}
      </div>
    </>
  );
}
