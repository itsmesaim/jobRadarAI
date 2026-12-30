import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { Brain, Plus, Trash2 } from "lucide-react";
import { userApi } from "../../../api/index";
import type { UserPreferences } from "../../../types";
import { EXPERIENCE_LEVELS } from "../constants";
import { EditableRow } from "../EditableRow";
import { errorText } from "../useRowDraft";
import { CharCount } from "../../../components/CharCount";
import { LIMITS, longField, newRoleProblem, splitList } from "../../../utils/limits";
import { StringList, listSummary } from "../StringList";
import { usePrefs } from "../usePrefs";

export const JOB_SEARCH_FIELDS = [
  "primary_role",
  "secondary_roles",
  "experience_level",
  "auto_score",
  "work_mode",
  "key_skills",
  "avoid_industries",
  "switching_from",
  "switching_to",
  "ats_boards",
] as const satisfies readonly (keyof UserPreferences)[];

const MODES = ["remote", "hybrid", "onsite"] as const;

export const modeSummary = (m: UserPreferences["work_mode"]) => {
  const on = MODES.filter((k) => m[k]);
  return on.length ? on.join(", ") : "No preference";
};

/** An entry for the careers-boards list: the server says whether it is a real board. */
export const checkBoardEntry = async (entry: string): Promise<string | null> => {
  try {
    const got = await userApi.checkBoard(entry);
    if (!got.ok) return got.message;
    toast.success(got.message);
    return null;
  } catch (e) {
    return (
      (e as { response?: { data?: { detail?: string } } }).response?.data?.detail ||
      "Could not check that link"
    );
  }
};

function SkillOverrides() {
  const { data, refetch } = useQuery({
    queryKey: ["skill-overrides"],
    queryFn: userApi.getSkillOverrides,
  });
  const [adding, setAdding] = useState(false);
  const [skill, setSkill] = useState("");
  const [context, setContext] = useState("");
  const overrides: { skill: string; context: string }[] = data?.overrides ?? [];
  const add = useMutation({
    mutationFn: () => userApi.addSkillOverride(skill.trim(), context.trim()),
    onSuccess: () => {
      refetch();
      setSkill("");
      setContext("");
      setAdding(false);
      toast.success("Skill override saved");
    },
    onError: (e) => void toast.error(errorText(e)),
  });
  const remove = useMutation({
    mutationFn: (s: string) => userApi.deleteSkillOverride(s),
    onSuccess: () => {
      refetch();
      toast.success("Override removed");
    },
  });
  return (
    <div className="s2-row">
      <div className="s2-k">
        Skills not on your CV<small>Counted when scoring, so they stop showing as gaps</small>
      </div>
      <div className="s2-v s2-wide">
        {overrides.length === 0 && !adding && <span className="s2-empty">None added</span>}
        {overrides.map((o) => (
          <div key={o.skill} className="s2-override">
            <Brain size={13} />
            <span>
              <strong>{o.skill}</strong> {o.context}
            </span>
            <button
              type="button"
              aria-label={`Remove ${o.skill}`}
              onClick={() => remove.mutate(o.skill)}
            >
              <Trash2 size={13} />
            </button>
          </div>
        ))}
        {adding ? (
          <div className="s2-stack">
            <input
              className="input"
              aria-label="Skill"
              placeholder="Skill (e.g. plotly)"
              value={skill}
              onChange={(e) => setSkill(e.target.value)}
            />
            <input
              className="input"
              aria-label="Your experience with it"
              placeholder="Your experience with it..."
              value={context}
              onChange={(e) => setContext(e.target.value)}
            />
            <CharCount value={skill} max={LIMITS.overrideSkill} />
            <CharCount value={context} max={LIMITS.overrideContext} />
            <div className="s2-actions">
              <button
                type="button"
                className="btn btn-primary"
                disabled={
                  !skill.trim() ||
                  !context.trim() ||
                  skill.trim().length > LIMITS.overrideSkill ||
                  context.trim().length > LIMITS.overrideContext ||
                  add.isPending
                }
                onClick={() => add.mutate()}
              >
                {add.isPending ? "Saving..." : "Save"}
              </button>
              <button type="button" className="btn btn-secondary" onClick={() => setAdding(false)}>
                Cancel
              </button>
            </div>
          </div>
        ) : (
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => setAdding(true)}>
            <Plus size={13} /> Add skill override
          </button>
        )}
      </div>
    </div>
  );
}

export function JobSearchSection() {
  const { prefs, saveRow } = usePrefs();
  const [advanced, setAdvanced] = useState(false);
  if (!prefs) return <p className="s2-loading">Loading...</p>;
  const level = EXPERIENCE_LEVELS.find((l) => l.value === prefs.experience_level);
  return (
    <div className="s2-card">
      <h2>Job search</h2>

      <EditableRow
        id="role"
        tourId="role"
        label="Role"
        hint="The titles we search for"
        summary={
          prefs.primary_role ? [prefs.primary_role, ...prefs.secondary_roles].join(", ") : null
        }
        emptyText="No role yet"
        source={{ primary_role: prefs.primary_role, secondary_roles: prefs.secondary_roles }}
        onSave={saveRow}
        validate={(draft) =>
          draft.primary_role === prefs.primary_role
            ? null
            : newRoleProblem("Primary role", draft.primary_role)
        }
      >
        {({ draft, update }) => (
          <div className="s2-stack">
            <label>
              <span>Primary role</span>
              <input
                className="input"
                value={draft.primary_role}
                onChange={(e) => update({ primary_role: e.target.value })}
                onPaste={(e) => {
                  const [first, ...rest] = splitList(e.clipboardData.getData("text"));
                  if (!rest.length) return;
                  e.preventDefault();
                  // Anything not accepted as another role stays in the box, to be seen.
                  const others = rest.filter((r) => !newRoleProblem("Role", r));
                  const room = Math.max(0, LIMITS.otherRoles - draft.secondary_roles.length);
                  const added = others.slice(0, room);
                  update({
                    primary_role: [first, ...rest.filter((r) => !added.includes(r))].join(", "),
                    secondary_roles: [...new Set([...draft.secondary_roles, ...added])],
                  });
                }}
              />
              <CharCount value={draft.primary_role} max={LIMITS.role} />
            </label>
            <div>
              <span className="s2-label">Also search for</span>
              <StringList
                label="Also search for"
                value={draft.secondary_roles}
                onChange={(secondary_roles) => update({ secondary_roles })}
                placeholder="e.g. AI Engineer"
                split
                max={LIMITS.otherRoles}
                entryMax={LIMITS.role}
                check={async (role) => newRoleProblem(`"${role}"`, role)}
              />
            </div>
          </div>
        )}
      </EditableRow>

      <EditableRow
        id="level"
        tourId="level"
        label="Experience level"
        hint="Helps spot jobs that are too senior or too junior"
        summary={level ? `${level.label} (${level.hint})` : null}
        emptyText="Not set"
        source={{ experience_level: prefs.experience_level }}
        onSave={saveRow}
      >
        {({ draft, update }) => (
          <div className="s2-pills" role="radiogroup" aria-label="Experience level">
            {EXPERIENCE_LEVELS.map((l) => (
              <button
                key={l.value}
                type="button"
                role="radio"
                aria-checked={draft.experience_level === l.value}
                className={draft.experience_level === l.value ? "on" : ""}
                onClick={() => update({ experience_level: l.value })}
              >
                {l.label} <small>{l.hint}</small>
              </button>
            ))}
          </div>
        )}
      </EditableRow>

      <EditableRow
        id="auto-score"
        label="Auto-scoring"
        hint="Scoring uses AI credits"
        summary={
          prefs.auto_score === false
            ? "Off. Use Score the rest when you want scores"
            : "On. The best new jobs are scored after each search"
        }
        source={{ auto_score: prefs.auto_score !== false }}
        onSave={saveRow}
      >
        {({ draft, update }) => (
          <label className="s2-check">
            <input
              type="checkbox"
              checked={draft.auto_score}
              onChange={(e) => update({ auto_score: e.target.checked })}
            />
            Score the best new jobs after a search
          </label>
        )}
      </EditableRow>

      <EditableRow
        id="work-mode"
        label="Work mode"
        hint="Onsite-only roles are flagged if onsite is off"
        summary={modeSummary(prefs.work_mode)}
        source={{ work_mode: prefs.work_mode }}
        onSave={saveRow}
      >
        {({ draft, update }) => (
          <div className="s2-pills">
            {MODES.map((m) => (
              <button
                key={m}
                type="button"
                aria-pressed={draft.work_mode[m]}
                className={draft.work_mode[m] ? "on" : ""}
                onClick={() =>
                  update({ work_mode: { ...draft.work_mode, [m]: !draft.work_mode[m] } })
                }
                style={{ textTransform: "capitalize" }}
              >
                {m}
              </button>
            ))}
          </div>
        )}
      </EditableRow>

      <EditableRow
        id="skills"
        label="Key skills"
        hint="Search queries only. About 8 short names"
        summary={listSummary(prefs.key_skills, "None")}
        source={{ key_skills: prefs.key_skills }}
        onSave={saveRow}
      >
        {({ draft, update }) => (
          <StringList
            label="Key skills"
            value={draft.key_skills}
            onChange={(key_skills) => update({ key_skills })}
            placeholder="e.g. React"
            max={LIMITS.skills}
            entryMax={LIMITS.skill}
            tone={{ color: "var(--accent-light)", textColor: "var(--accent)" }}
          />
        )}
      </EditableRow>

      <EditableRow
        id="avoid"
        label="Industries to avoid"
        hint="Flagged even when your skills fit"
        summary={listSummary(prefs.avoid_industries, "None")}
        source={{ avoid_industries: prefs.avoid_industries }}
        onSave={saveRow}
      >
        {({ draft, update }) => (
          <StringList
            label="Industries to avoid"
            value={draft.avoid_industries}
            onChange={(avoid_industries) => update({ avoid_industries })}
            placeholder="e.g. Payments"
            max={LIMITS.industries}
            entryMax={LIMITS.industry}
            tone={{ color: "var(--danger-bg)", textColor: "var(--danger)" }}
          />
        )}
      </EditableRow>

      <button
        type="button"
        className="s2-adv"
        aria-expanded={advanced}
        onClick={() => setAdvanced((v) => !v)}
      >
        <span>Advanced</span>
        <span>
          Career pages, changing field, skills not on your CV {advanced ? "\u25B4" : "\u25BE"}
        </span>
      </button>
      {advanced && (
        <>
          <EditableRow
            id="boards"
            label="Company career pages"
            hint="Greenhouse, Lever or Ashby URLs, or greenhouse:stripe. Free public feeds"
            summary={
              prefs.ats_boards.length
                ? `${prefs.ats_boards.length} added: ${prefs.ats_boards.join(", ")}`
                : null
            }
            emptyText="None added"
            source={{ ats_boards: prefs.ats_boards }}
            onSave={saveRow}
          >
            {({ draft, update }) => (
              <StringList
                label="Company career pages"
                value={draft.ats_boards}
                onChange={(ats_boards) => update({ ats_boards })}
                placeholder="https://boards.greenhouse.io/stripe"
                max={LIMITS.boards}
                entryMax={LIMITS.board}
                check={checkBoardEntry}
              />
            )}
          </EditableRow>

          <EditableRow
            id="switching"
            label="Changing stack or field"
            hint="Treated as your goal, never as experience you have"
            summary={
              prefs.switching_from || prefs.switching_to
                ? `${prefs.switching_from || "?"} to ${prefs.switching_to || "?"}`
                : null
            }
            emptyText="Not changing"
            source={{ switching_from: prefs.switching_from, switching_to: prefs.switching_to }}
            onSave={saveRow}
            validate={(draft) =>
              longField(
                draft,
                { switching_from: prefs.switching_from, switching_to: prefs.switching_to },
                {
                  switching_from: ["From", LIMITS.switching],
                  switching_to: ["To", LIMITS.switching],
                },
              )
            }
          >
            {({ draft, update }) => (
              <div className="s2-stack">
                <label>
                  <span>From</span>
                  <input
                    className="input"
                    placeholder="e.g. Java backend"
                    value={draft.switching_from}
                    onChange={(e) => update({ switching_from: e.target.value })}
                  />
                  <CharCount value={draft.switching_from} max={LIMITS.switching} />
                </label>
                <label>
                  <span>To</span>
                  <input
                    className="input"
                    placeholder="e.g. AI engineering"
                    value={draft.switching_to}
                    onChange={(e) => update({ switching_to: e.target.value })}
                  />
                  <CharCount value={draft.switching_to} max={LIMITS.switching} />
                </label>
              </div>
            )}
          </EditableRow>

          <SkillOverrides />
        </>
      )}
    </div>
  );
}
