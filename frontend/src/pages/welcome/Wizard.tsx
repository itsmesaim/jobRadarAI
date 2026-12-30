import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Navigate, useNavigate } from "react-router-dom";
import toast from "react-hot-toast";
import { CountryPicker } from "../../components/CountryPicker";
import { cvApi, userApi } from "../../api/index";
import { APP_NAME } from "../../config";
import type { Market } from "../../types";
import { fromServer } from "../../utils/defaultPrefs";
import { addMarket, addMarkets, suggestCountry } from "../../utils/markets";
import { getReadyGaps, isUnknownCountry } from "../../utils/profileCompleteness";
import { PREFERENCES_KEY } from "../../utils/queryKeys";
import { EXPERIENCE_LEVELS } from "../settings/constants";
import { saveRowPrefs, saveRowPrefsWith } from "../settings/savePrefs";
import { ANSWERS } from "../settings/sections/CountriesSection";
import { CvRow } from "../settings/sections/ProfileSection";
import { CharCount } from "../../components/CharCount";
import { LIMITS, newRoleProblem, splitList } from "../../utils/limits";
import { firstStep, stepProblem, WIZARD_STEPS, type StepId, type WizardForm } from "./steps";

function RemoveCountry({ name, onClick }: { name: string; onClick: () => void }) {
  return (
    <button type="button" className="wz-remove" onClick={onClick} aria-label={`Remove ${name}`}>
      <span aria-hidden="true">×</span> Remove
    </button>
  );
}

/** The short first-time setup. Same fields and the same save as Settings, nothing else. */
export function Wizard() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const { data: cv, isFetched: cvDone } = useQuery({
    queryKey: ["cv"],
    queryFn: cvApi.get,
    retry: false,
  });
  const { data: raw } = useQuery({ queryKey: PREFERENCES_KEY, queryFn: userApi.getPreferences });
  const [step, setStep] = useState<StepId | null>(null);
  const [form, setForm] = useState<WizardForm | null>(null);
  const [saving, setSaving] = useState(false);
  const [country, setCountry] = useState("");
  const [showProblem, setShowProblem] = useState(false);
  const [alreadyDone, setAlreadyDone] = useState(false);

  // Start where the first gap is, once, when both answers are in. Someone with no gap never sees this.
  useEffect(() => {
    if (!raw || !cvDone || step) return;
    const prefs = fromServer(raw);
    const start = firstStep(getReadyGaps(cv, prefs));
    if (start === "done") return setAlreadyDone(true);
    setForm({
      primary_role: prefs.primary_role,
      experience_level: prefs.experience_level,
      markets: prefs.markets ?? [],
      nationality: prefs.nationality,
    });
    setStep(start);
  }, [raw, cvDone, cv, step]);

  // A CV upload fills the role, level and countries it finds. While still on the CV step, take them
  // in, so the next screens show them and Next never saves an older blank copy over them.
  useEffect(() => {
    if (step !== "cv" || !raw) return;
    const prefs = fromServer(raw);
    setForm({
      primary_role: prefs.primary_role,
      experience_level: prefs.experience_level,
      markets: prefs.markets ?? [],
      nationality: prefs.nationality,
    });
  }, [raw, step]);

  if (alreadyDone) return <Navigate to="/" replace />;
  if (!step || !form) return <p className="s2-loading">Loading...</p>;

  const set = (patch: Partial<WizardForm>) => setForm({ ...form, ...patch });
  const setMarket = (i: number, patch: Partial<Market>) =>
    set({ markets: form.markets.map((m, j) => (j === i ? { ...m, ...patch } : m)) });
  const index = WIZARD_STEPS.findIndex((s) => s.id === step);
  const problem = stepProblem(step, form, !!cv);

  const save = async (id: StepId) => {
    if (id === "role")
      await saveRowPrefs({
        primary_role: form.primary_role.trim(),
        ...(form.extra_roles?.length ? { secondary_roles: form.extra_roles } : {}),
        experience_level: form.experience_level || "mid",
      });
    if (id === "countries")
      await saveRowPrefsWith((fresh) => ({
        // Keep anything the server has that this screen did not show, and take this screen's answers.
        markets: form.markets.length ? form.markets : fresh.markets,
      }));
    if (id === "nationality") await saveRowPrefs({ nationality: form.nationality.trim() });
    await queryClient.invalidateQueries({ queryKey: PREFERENCES_KEY });
  };

  const next = async () => {
    if (problem) return setShowProblem(true);
    setSaving(true);
    try {
      await save(step);
      setShowProblem(false);
      setStep(index + 1 < WIZARD_STEPS.length ? WIZARD_STEPS[index + 1].id : "done");
    } catch (e) {
      toast.error(
        (e as { response?: { data?: { detail?: string } } }).response?.data?.detail ||
          "Could not save. Try again.",
      );
    } finally {
      setSaving(false);
    }
  };

  if (step === "done")
    return (
      <div className="s2-wizard">
        <h1>You are set</h1>
        <p>
          {APP_NAME} will use this to find and score jobs for you. You can change anything later in
          Settings.
        </p>
        <button type="button" className="btn btn-primary" onClick={() => navigate("/")}>
          Find jobs
        </button>
      </div>
    );

  return (
    <div className="s2-wizard">
      <ol className="wz-steps" aria-hidden="true">
        {WIZARD_STEPS.map((st, i) => (
          <li key={st.id} className={i < index ? "is-done" : i === index ? "is-now" : ""}>
            <span>{i < index ? "✓" : i + 1}</span>
          </li>
        ))}
      </ol>
      <p className="wz-count" aria-live="polite">
        Step {index + 1} of {WIZARD_STEPS.length}
      </p>
      <h1>{WIZARD_STEPS[index].title}</h1>
      <p className="wz-hint">{WIZARD_STEPS[index].hint}</p>

      {step === "cv" && (
        <div className="s2-card">
          <CvRow />
        </div>
      )}

      {step === "role" && (
        <div className="s2-stack" style={{ maxWidth: "none" }}>
          <label>
            <span>Primary role</span>
            <input
              className="input"
              value={form.primary_role}
              placeholder="e.g. Backend Developer"
              onChange={(e) => set({ primary_role: e.target.value })}
              onPaste={(e) => {
                const [first, ...rest] = splitList(e.clipboardData.getData("text"));
                if (!rest.length) return;
                e.preventDefault();
                const extra = rest
                  .filter((r) => !newRoleProblem("Role", r))
                  .slice(0, LIMITS.otherRoles);
                set({ primary_role: first, extra_roles: extra });
              }}
            />
            <CharCount value={form.primary_role} max={LIMITS.role} />
          </label>
          {!!form.extra_roles?.length && (
            <p className="s2-note">Also searching for: {form.extra_roles.join(", ")}</p>
          )}
          <div role="radiogroup" aria-label="Experience level" className="s2-pills">
            {EXPERIENCE_LEVELS.map((l) => (
              <button
                key={l.value}
                type="button"
                role="radio"
                aria-checked={form.experience_level === l.value}
                className={form.experience_level === l.value ? "on" : ""}
                onClick={() => set({ experience_level: l.value })}
              >
                {l.label} <small>{l.hint}</small>
              </button>
            ))}
          </div>
        </div>
      )}

      {step === "countries" && (
        <div className="s2-stack" style={{ maxWidth: "none" }}>
          {form.markets.map((m, i) =>
            isUnknownCountry(m) ? (
              <fieldset key={m.country} className="mkt">
                <legend>{m.country}</legend>
                <RemoveCountry
                  name={m.country}
                  onClick={() => set({ markets: form.markets.filter((_, j) => j !== i) })}
                />
                <p className="s2-note">Not a country we recognise, so it is ignored.</p>
                {suggestCountry(m.country) && (
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => setMarket(i, { country: suggestCountry(m.country)! })}
                  >
                    Did you mean {suggestCountry(m.country)}?
                  </button>
                )}
              </fieldset>
            ) : (
              <fieldset key={m.country} className="mkt">
                <legend>{m.country}</legend>
                <RemoveCountry
                  name={m.country}
                  onClick={() => set({ markets: form.markets.filter((_, j) => j !== i) })}
                />
                <label className="s2-check">
                  <input
                    type="checkbox"
                    checked={m.active}
                    onChange={(e) => setMarket(i, { active: e.target.checked })}
                  />
                  Searching here
                </label>
                {m.country !== "Remote" && (
                  <div role="radiogroup" aria-label={`Can you work in ${m.country}?`}>
                    <span className="s2-label">Can you work in {m.country}?</span>
                    {ANSWERS.map(([value, label, hint]) => (
                      <label key={value} className="mkt-choice">
                        <input
                          type="radio"
                          name={`w-${m.country}`}
                          checked={m.sponsorship === value}
                          onChange={() => setMarket(i, { sponsorship: value })}
                        />
                        <span>
                          <strong>{label}</strong>
                          <small>{hint}</small>
                        </span>
                      </label>
                    ))}
                  </div>
                )}
              </fieldset>
            ),
          )}
          <div className="s2-actions">
            <CountryPicker
              taken={form.markets.map((m) => m.country)}
              value={country}
              onChange={setCountry}
              onAddMany={(list) => set({ markets: addMarkets(form.markets, list) })}
            />
            <button
              type="button"
              className="btn btn-secondary"
              disabled={!country}
              onClick={() => {
                set({ markets: addMarket(form.markets, country) });
                setCountry("");
              }}
            >
              Add country
            </button>
          </div>
        </div>
      )}

      {step === "nationality" && (
        <label className="s2-stack">
          <span>Nationality</span>
          <input
            className="input"
            value={form.nationality}
            placeholder="e.g. Indian"
            onChange={(e) => set({ nationality: e.target.value })}
          />
          <span className="s2-note">
            General background. Whether you need sponsorship was asked for each country.
          </span>
        </label>
      )}

      {showProblem && problem && (
        <p role="alert" className="s2-error">
          {problem}
        </p>
      )}
      <div className="s2-actions">
        {index > 0 && (
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => {
              setShowProblem(false);
              setStep(WIZARD_STEPS[index - 1].id);
            }}
          >
            Back
          </button>
        )}
        <button type="button" className="btn btn-primary" disabled={saving} onClick={next}>
          {saving ? "Saving..." : index + 1 === WIZARD_STEPS.length ? "Finish" : "Next"}
        </button>
      </div>
    </div>
  );
}
