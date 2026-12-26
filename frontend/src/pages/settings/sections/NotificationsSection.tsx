import { useEffect, useState } from "react";
import { supportApi } from "../../../api/index";
import type { UserPreferences } from "../../../types";
import { DEFAULT_REMINDER_HOURS_LABEL, REMINDER_HOUR_OPTIONS } from "../constants";
import { EditableRow } from "../EditableRow";
import { TimezonePicker, localTime } from "../TimezonePicker";
import { usePrefs } from "../usePrefs";
import toast from "react-hot-toast";

const hourLabel = (h: number) =>
  REMINDER_HOUR_OPTIONS.find((o) => o.hour === h)?.label ?? `${h}:00`;

/** Fields this section edits, one entry per row. The coverage test reads this. */
export const NOTIFICATION_FIELDS = [
  "email_reminders_enabled",
  "reminder_hours",
  "timezone",
  "job_tag_days",
  "job_old_days",
  "followup_days",
  "saved_followup_days",
] as const satisfies readonly (keyof UserPreferences)[];

export const ageProblem = (d: { job_tag_days?: number; job_old_days?: number }): string | null =>
  (d.job_tag_days ?? 0) >= (d.job_old_days ?? 1)
    ? "The tag day must come before the Old jobs day."
    : null;

function MarketingRow() {
  const [on, setOn] = useState<boolean | null>(null);
  useEffect(() => {
    supportApi
      .getMarketing()
      .then(setOn)
      .catch(() => setOn(false));
  }, []);
  if (on === null) return null;
  return (
    <EditableRow
      id="marketing"
      label="Product news and offers"
      hint="Service notices such as downtime are always sent"
      summary={on ? "You get news and offers" : "Off"}
      source={{ opt_in: on }}
      onSave={async (d) => {
        await supportApi.setMarketing(d.opt_in);
        setOn(d.opt_in);
        toast.success("Saved");
      }}
    >
      {({ draft, update }) => (
        <label className="s2-check">
          <input
            type="checkbox"
            checked={draft.opt_in}
            onChange={(e) => update({ opt_in: e.target.checked })}
          />
          Email me about new features and offers
        </label>
      )}
    </EditableRow>
  );
}

export function NotificationsSection() {
  const { prefs, saveRow } = usePrefs();
  const [advanced, setAdvanced] = useState(false);
  if (!prefs) return <p className="s2-loading">Loading...</p>;
  const days = (k: "job_tag_days" | "job_old_days" | "followup_days" | "saved_followup_days") =>
    prefs[k] ?? "?";
  return (
    <>
      <div className="s2-card">
        <h2>Notifications</h2>

        <EditableRow
          id="reminders"
          label="Email reminders"
          hint="Up to 3 emails a day about unapplied jobs scoring 8 or more"
          summary={
            prefs.email_reminders_enabled
              ? `On, at ${
                  prefs.reminder_hours.length
                    ? prefs.reminder_hours.map(hourLabel).join(", ")
                    : `${DEFAULT_REMINDER_HOURS_LABEL} (default)`
                }`
              : "Off"
          }
          source={{
            email_reminders_enabled: prefs.email_reminders_enabled,
            reminder_hours: prefs.reminder_hours,
          }}
          onSave={saveRow}
        >
          {({ draft, update }) => (
            <>
              <label className="s2-check">
                <input
                  type="checkbox"
                  checked={draft.email_reminders_enabled}
                  onChange={(e) => update({ email_reminders_enabled: e.target.checked })}
                />
                Remind me to apply to high-scoring jobs
              </label>
              {draft.email_reminders_enabled && (
                <div>
                  <p className="s2-note">
                    Pick the times in your own timezone. None picked uses the app default (
                    {DEFAULT_REMINDER_HOURS_LABEL}).
                  </p>
                  <div className="s2-pills">
                    {REMINDER_HOUR_OPTIONS.map((o) => {
                      const on = draft.reminder_hours.includes(o.hour);
                      return (
                        <button
                          key={o.hour}
                          type="button"
                          aria-pressed={on}
                          className={on ? "on" : ""}
                          onClick={() =>
                            update({
                              reminder_hours: on
                                ? draft.reminder_hours.filter((h) => h !== o.hour)
                                : [...draft.reminder_hours, o.hour].sort((a, b) => a - b),
                            })
                          }
                        >
                          {o.label}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}
            </>
          )}
        </EditableRow>

        <EditableRow
          id="timezone"
          label="Timezone"
          hint="Auto search (5am and 5pm) and reminder emails run in this timezone"
          summary={
            <>
              {prefs.timezone.replace(/_/g, " ")}
              {localTime(prefs.timezone) && (
                <span className="s2-note"> · now {localTime(prefs.timezone)}</span>
              )}
            </>
          }
          source={{ timezone: prefs.timezone }}
          onSave={saveRow}
        >
          {({ draft, update }) => (
            <TimezonePicker value={draft.timezone} onChange={(timezone) => update({ timezone })} />
          )}
        </EditableRow>

        <MarketingRow />

        <button
          type="button"
          className="s2-adv"
          aria-expanded={advanced}
          onClick={() => setAdvanced((v) => !v)}
        >
          <span>Advanced</span>
          <span>Old jobs and follow-up timing {advanced ? "\u25B4" : "\u25BE"}</span>
        </button>
        {advanced && (
          <EditableRow
            id="job-age"
            label="Old jobs and follow-ups"
            hint="Nothing is deleted. Saved, applied and later jobs are never hidden"
            summary={`Old tag after ${days("job_tag_days")} days, Old jobs after ${days("job_old_days")}. Follow up applied after ${days("followup_days")}, saved after ${days("saved_followup_days")}.`}
            source={{
              job_tag_days: prefs.job_tag_days,
              job_old_days: prefs.job_old_days,
              followup_days: prefs.followup_days,
              saved_followup_days: prefs.saved_followup_days,
            }}
            validate={ageProblem}
            onSave={saveRow}
          >
            {({ draft, update }) => (
              <div className="s2-grid">
                {(
                  [
                    ["job_tag_days", "Tag as old after (days)"],
                    ["job_old_days", "Move to Old jobs after (days)"],
                    ["followup_days", "Follow up applied jobs after (days)"],
                    ["saved_followup_days", "Remind about saved jobs after (days)"],
                  ] as const
                ).map(([key, label]) => (
                  <label key={key}>
                    <span>{label}</span>
                    <input
                      className="input"
                      type="number"
                      min={1}
                      max={365}
                      value={draft[key] ?? ""}
                      onChange={(e) =>
                        update({ [key]: e.target.value ? Number(e.target.value) : undefined })
                      }
                    />
                  </label>
                ))}
              </div>
            )}
          </EditableRow>
        )}
      </div>
    </>
  );
}
