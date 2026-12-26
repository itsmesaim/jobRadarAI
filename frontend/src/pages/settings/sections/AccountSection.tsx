import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { authApi, userApi } from "../../../api/index";
import { MfaCard } from "../../../components/MfaSetup";
import { SupportForm } from "../../../components/SupportForm";
import { useThemeStore } from "../../../hooks/useStores";
import { DataPrivacySection } from "../DataPrivacyPanel";
import { EditableRow } from "../EditableRow";
import { JobCleanupSection } from "../JobCleanupPanel";
import { DangerZone } from "./DangerZone";

const blank = { current: "", next: "", confirm: "" };

export const passwordProblem = (d: typeof blank): string | null => {
  if (d.next && d.next.length < 8) return "New password must be at least 8 characters.";
  if (d.confirm && d.next !== d.confirm) return "New passwords do not match.";
  return null;
};

export async function downloadMyData() {
  try {
    const data = await userApi.exportData();
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = `jobradar-data-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(url);
    toast.success("Data downloaded");
  } catch {
    toast.error("Export failed");
  }
}

export function AccountSection() {
  const { dark, toggle } = useThemeStore();
  const [contact, setContact] = useState(false);
  const [cleanup, setCleanup] = useState(false);
  const { data: summary } = useQuery({
    queryKey: ["data-summary"],
    queryFn: userApi.getDataSummary,
  });
  return (
    <>
      <div className="s2-card">
        <h2>Account</h2>

        <EditableRow
          id="theme"
          label="Appearance"
          hint="Same theme as the top bar"
          summary={dark ? "Dark" : "Light"}
          source={{ dark }}
          onSave={async (d) => {
            if (d.dark !== dark) toggle();
          }}
        >
          {({ draft, update }) => (
            <div className="s2-pills">
              <button
                type="button"
                className={!draft.dark ? "on" : ""}
                onClick={() => update({ dark: false })}
              >
                Light
              </button>
              <button
                type="button"
                className={draft.dark ? "on" : ""}
                onClick={() => update({ dark: true })}
              >
                Dark
              </button>
            </div>
          )}
        </EditableRow>

        <EditableRow
          id="password"
          label="Password"
          summary="Set"
          editLabel="Change"
          source={blank}
          validate={passwordProblem}
          onSave={async (d) => {
            if (!d.current || !d.next || !d.confirm) throw new Error("Fill in all three fields.");
            const res = await authApi.changePassword(d.current, d.next);
            toast.success(res.message);
          }}
        >
          {({ draft, update }) => (
            <div className="s2-stack">
              <label>
                <span>Current password</span>
                <input
                  className="input"
                  type="password"
                  autoComplete="current-password"
                  value={draft.current}
                  onChange={(e) => update({ current: e.target.value })}
                />
              </label>
              <label>
                <span>New password</span>
                <input
                  className="input"
                  type="password"
                  autoComplete="new-password"
                  placeholder="Min. 8 characters"
                  value={draft.next}
                  onChange={(e) => update({ next: e.target.value })}
                />
              </label>
              <label>
                <span>Confirm new password</span>
                <input
                  className="input"
                  type="password"
                  autoComplete="new-password"
                  value={draft.confirm}
                  onChange={(e) => update({ confirm: e.target.value })}
                />
              </label>
              <p className="s2-note">
                Forgot your password? <a href="/forgot-password">Reset via email</a>
              </p>
            </div>
          )}
        </EditableRow>

        <div className="s2-row">
          <div className="s2-k">
            Two-step sign-in<small>A 6-digit code from an authenticator app</small>
          </div>
          <div className="s2-v s2-wide">
            <MfaCard />
          </div>
        </div>

        <div className="s2-row">
          <div className="s2-k">
            Contact us<small>Problems, questions, or more credits</small>
          </div>
          <div className="s2-v">We reply to your account email.</div>
          <button type="button" className="btn btn-secondary" onClick={() => setContact((v) => !v)}>
            {contact ? "Close" : "Write to us"}
          </button>
          {contact && (
            <div className="s2-form">
              <SupportForm />
            </div>
          )}
        </div>
      </div>

      <div className="s2-card">
        <h2>Your data</h2>
        <DataPrivacySection
          summary={summary}
          onExport={downloadMyData}
          onDeleteCv={() => {}}
          deleteCvPending={false}
          onDeleteAccount={() => {}}
          showDanger={false}
        />
        <div className="s2-row">
          <div className="s2-k">
            Clean up jobs<small>Remove old or unwanted jobs from your list</small>
          </div>
          <div className="s2-v">Worked-on jobs are never removed by the old-listings filter.</div>
          <button type="button" className="btn btn-secondary" onClick={() => setCleanup((v) => !v)}>
            {cleanup ? "Close" : "Open"}
          </button>
          {cleanup && (
            <div className="s2-form">
              <JobCleanupSection />
            </div>
          )}
        </div>
      </div>

      <DangerZone />
    </>
  );
}
