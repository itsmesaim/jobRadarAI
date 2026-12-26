import { useSearchParams } from "react-router-dom";
import { LeaveGuardProvider } from "./settings/LeaveGuard";
import { resolveSection } from "./settings/sections";
import { AiSection } from "./settings/sections/AiSection";
import { DocumentsSection } from "./settings/sections/DocumentsSection";
import { JobSearchSection } from "./settings/sections/JobSearchSection";
import { ProfileSection } from "./settings/sections/ProfileSection";
import { AccountSection } from "./settings/sections/AccountSection";
import { NotificationsSection } from "./settings/sections/NotificationsSection";
import { SettingsShell } from "./settings/SettingsShell";

const PORTED: Record<string, () => JSX.Element> = {
  profile: ProfileSection,
  "job-search": JobSearchSection,
  documents: DocumentsSection,
  ai: AiSection,
  notifications: NotificationsSection,
  account: AccountSection,
};

/** /settings-preview: the new Settings, one section at a time. Not linked from anywhere.
 *  Sections that are not moved yet say so and point to the current page. */
export function SettingsPreviewPage() {
  const [params, setParams] = useSearchParams();
  const section = resolveSection(params.get("section"));
  const Body = PORTED[section ?? "profile"];
  return (
    <LeaveGuardProvider>
      <SettingsShell
        section={section}
        onSelect={(id) => setParams(id ? { section: id } : {}, { replace: true })}
      >
        {Body ? (
          <Body />
        ) : (
          <div className="s2-card">
            <h2>Not moved yet</h2>
            <p className="s2-note" style={{ padding: "0 18px 18px" }}>
              This section is still on the current <a href="/settings">Settings page</a>.
            </p>
          </div>
        )}
      </SettingsShell>
    </LeaveGuardProvider>
  );
}
