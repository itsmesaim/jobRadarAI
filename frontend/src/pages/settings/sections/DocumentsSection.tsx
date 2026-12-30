import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { X } from "lucide-react";
import { cvApi } from "../../../api/index";
import type { UserPreferences } from "../../../types";
import { CV_SECTION_KEYS, CV_TEMPLATE_PRESETS } from "../constants";
import { EditableRow } from "../EditableRow";
import { usePending } from "../pending";
import { LatexTemplateSection } from "../LatexTemplatePanel";
import { TemplatePicker } from "../TemplatePicker";
import { TagInput, ShowcaseRow } from "../widgets";
import { usePrefs } from "../usePrefs";

export const DOCUMENT_FIELDS = [
  "showcase_projects",
  "cv_template_preset",
  "cv_sections",
] as const satisfies readonly (keyof UserPreferences)[];

const MAX_FLAGSHIP = 12;

/** Add a name to the end of the list, or take it off when it is already there. */
export function toggleFlagship(list: string[], name: string): string[] {
  const n = name.trim();
  if (!n) return list;
  if (list.includes(n)) return list.filter((x) => x !== n);
  return list.length >= MAX_FLAGSHIP ? list : [...list, n];
}

type Cv = Awaited<ReturnType<typeof cvApi.get>>;

function FlagshipEditor({
  cv,
  value,
  onChange,
}: {
  cv: Cv | undefined;
  value: string[];
  onChange: (next: string[]) => void;
}) {
  const [typed, setTyped] = useState("");
  const full = value.length >= MAX_FLAGSHIP && !!typed.trim() && !value.includes(typed.trim());
  const addTyped = () => {
    if (full) return false;
    onChange(value.includes(typed.trim()) ? value : toggleFlagship(value, typed));
    setTyped("");
    return true;
  };
  usePending(!!typed.trim(), async () => addTyped());
  const projects = (cv?.structured?.projects || []).filter((p) => (p.name || "").trim());
  const jobs = (cv?.structured?.experience || [])
    .map((e) => ({
      name: [e.title, e.company].filter(Boolean).join(" @ "),
      meta: [e.start, e.end].filter(Boolean).join(" - "),
    }))
    .filter((j) => j.name);
  const onCv = new Set([...projects.map((p) => (p.name || "").trim()), ...jobs.map((j) => j.name)]);
  const row = (name: string, meta: string, key: string) => (
    <li key={key}>
      <ShowcaseRow
        name={name}
        meta={meta}
        order={value.indexOf(name)}
        onToggle={() => onChange(toggleFlagship(value, name))}
      />
    </li>
  );
  return (
    <div>
      <p className="s2-note">
        Pick the work you want to be known for, in order. Scores rank matching jobs higher, and your
        tailored CV and cover letter lead with #1.
      </p>
      {cv === undefined ? (
        <p className="settings-pick-empty">Loading your CV...</p>
      ) : !cv?.structured ? (
        <p className="settings-pick-empty">
          Upload a CV and we will list your projects and jobs here.
        </p>
      ) : (
        <>
          {projects.length > 0 && (
            <div className="settings-pick-group">
              <p className="settings-pick-heading">Projects on your CV</p>
              <ul className="settings-pick-list">
                {projects.map((p) =>
                  row(
                    (p.name || "").trim(),
                    [p.description, (p.tech || []).slice(0, 4).join(", ")]
                      .filter(Boolean)
                      .join(" · "),
                    `p-${p.name}`,
                  ),
                )}
              </ul>
            </div>
          )}
          {jobs.length > 0 && (
            <div className="settings-pick-group">
              <p className="settings-pick-heading">Jobs on your CV</p>
              <ul className="settings-pick-list">
                {jobs.map((j, i) => row(j.name, j.meta, `j-${i}`))}
              </ul>
            </div>
          )}
        </>
      )}
      {value.length > 0 && (
        <div className="settings-pick-chosen">
          <div className="settings-pick-chosen-bar">
            <p className="settings-pick-heading">Your order</p>
            <button type="button" className="btn btn-ghost btn-sm" onClick={() => onChange([])}>
              Clear all
            </button>
          </div>
          <ol className="settings-pick-order">
            {value.map((p, i) => (
              <li key={p}>
                <span className="settings-pick-num" aria-hidden>
                  {i + 1}
                </span>
                <span className="settings-pick-order-name">
                  {p}
                  {cv?.structured && !onCv.has(p) && (
                    <span className="settings-pick-meta">not on your CV</span>
                  )}
                </span>
                <button
                  type="button"
                  className="settings-pick-order-remove"
                  aria-label={`Remove ${p}`}
                  onClick={() => onChange(value.filter((x) => x !== p))}
                >
                  <X size={14} />
                </button>
              </li>
            ))}
          </ol>
        </div>
      )}
      {full && <p className="s2-error">Up to {MAX_FLAGSHIP}. Remove one first.</p>}
      <TagInput
        value={typed}
        onChange={setTyped}
        onAdd={() => void addTyped()}
        placeholder="Not on the list? Type it and press Enter"
      />
    </div>
  );
}

export function DocumentsSection() {
  const { prefs, saveRow } = usePrefs();
  const { data: cv } = useQuery({ queryKey: ["cv"], queryFn: cvApi.get, retry: false });
  const [advanced, setAdvanced] = useState(false);
  if (!prefs) return <p className="s2-loading">Loading...</p>;
  const preset = prefs.cv_template_preset || "slate";
  const presetLabel = CV_TEMPLATE_PRESETS.find((p) => p.id === preset)?.label ?? preset;
  const hidden = CV_SECTION_KEYS.filter((s) => prefs.cv_sections?.[s.id] === false).map(
    (s) => s.label,
  );
  return (
    <div className="s2-card">
      <h2>CV and documents</h2>

      <EditableRow
        id="flagship"
        tourId="flagship"
        label="Flagship work"
        hint="The projects and jobs your CV and cover letter lead with"
        summary={
          prefs.showcase_projects.length
            ? prefs.showcase_projects.map((p, i) => `${i + 1}. ${p}`).join("  ")
            : null
        }
        emptyText="None picked"
        source={{ showcase_projects: prefs.showcase_projects }}
        onSave={saveRow}
      >
        {({ draft, update }) => (
          <FlagshipEditor
            cv={cv}
            value={draft.showcase_projects}
            onChange={(showcase_projects) => update({ showcase_projects })}
          />
        )}
      </EditableRow>

      <EditableRow
        id="template"
        label="CV template"
        hint="Ignored if you upload your own LaTeX"
        summary={`${presetLabel}${hidden.length ? `. Left out: ${hidden.join(", ")}` : ""}`}
        source={{ cv_template_preset: preset, cv_sections: prefs.cv_sections ?? {} }}
        onSave={saveRow}
      >
        {({ draft, update }) => (
          <div className="s2-stack" style={{ maxWidth: "none" }}>
            <TemplatePicker
              selected={draft.cv_template_preset || "slate"}
              onSelect={(id) => update({ cv_template_preset: id })}
            />
            <span className="s2-label">Sections on the PDF (built-in templates only)</span>
            <div className="s2-pills">
              {CV_SECTION_KEYS.map(({ id, label }) => {
                const on = draft.cv_sections?.[id] !== false;
                return (
                  <button
                    key={id}
                    type="button"
                    aria-pressed={on}
                    className={on ? "on" : ""}
                    onClick={() =>
                      update({ cv_sections: { ...(draft.cv_sections || {}), [id]: !on } })
                    }
                  >
                    {label}
                  </button>
                );
              })}
            </div>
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
        <span>Your own LaTeX template {advanced ? "\u25B4" : "\u25BE"}</span>
      </button>
      {advanced && (
        <div className="s2-form">
          <LatexTemplateSection />
        </div>
      )}
    </div>
  );
}
