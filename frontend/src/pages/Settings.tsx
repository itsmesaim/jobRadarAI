import { useQuery } from "@tanstack/react-query";
import { useNavigate, useSearchParams } from "react-router-dom";
import { cvApi, userApi } from "../api/index";
import { fromServer } from "../utils/defaultPrefs";
import { getReadyGaps } from "../utils/profileCompleteness";
import { PREFERENCES_KEY } from "../utils/queryKeys";
import { LeaveGuardProvider } from "./settings/LeaveGuard";
import { resolveSection } from "./settings/sections";
import { CountriesSection } from "./settings/sections/CountriesSection";
import { AiSection } from "./settings/sections/AiSection";
import { DocumentsSection } from "./settings/sections/DocumentsSection";
import { JobSearchSection } from "./settings/sections/JobSearchSection";
import { ProfileSection } from "./settings/sections/ProfileSection";
import { AccountSection } from "./settings/sections/AccountSection";
import { NotificationsSection } from "./settings/sections/NotificationsSection";
import { SettingsShell } from "./settings/SettingsShell";

const PORTED: Record<string, () => JSX.Element> = {
  profile: ProfileSection,
  countries: CountriesSection,
  "job-search": JobSearchSection,
  documents: DocumentsSection,
  ai: AiSection,
  notifications: NotificationsSection,
  account: AccountSection,
};

/** /settings: seven sections, each a list of rows that show their value and edit on click. */
export function SettingsPage() {
  const [params, setParams] = useSearchParams();
  const navigate = useNavigate();
  // ?section=<id>, or an old ?group=<id> from a bookmark or an email.
  const section = resolveSection(params.get("section") ?? params.get("group"));
  const Body = PORTED[section ?? "profile"];
  const { data: cv, isPending: cvLoading } = useQuery({
    queryKey: ["cv"],
    queryFn: cvApi.get,
    retry: false,
  });
  const { data: raw } = useQuery({ queryKey: PREFERENCES_KEY, queryFn: userApi.getPreferences });
  // Gaps are shown only once both answers are in, so "Ready" never flashes as "N left".
  const gaps = raw && !cvLoading ? getReadyGaps(cv, fromServer(raw)) : [];
  const go = (id: string) => setParams({ section: id }, { replace: true });
  return (
    <LeaveGuardProvider>
      <SettingsShell
        section={section}
        missing={gaps.length}
        onFinishSetup={() => navigate("/welcome")}
        onSelect={(id) => setParams(id ? { section: id } : {}, { replace: true })}
      >
        {gaps.length > 0 && (
          <div className="s2-banner" role="status">
            <span>
              To finish setup:{" "}
              {gaps.map((g, i) => (
                <span key={g.key}>
                  {i > 0 && ", "}
                  <button type="button" className="s2-link" onClick={() => go(g.section)}>
                    {g.label}
                  </button>
                </span>
              ))}
              .
            </span>
          </div>
        )}
        <Body />
      </SettingsShell>
    </LeaveGuardProvider>
  );
}
