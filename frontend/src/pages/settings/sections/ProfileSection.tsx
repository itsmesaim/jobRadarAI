import { useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { Loader, Upload } from "lucide-react";
import { cvApi, userApi } from "../../../api/index";
import {
  LimitContactModal,
  limitKindFor,
  type LimitKind,
} from "../../../components/LimitContactModal";
import { PREFERENCES_KEY, refreshCv } from "../../../utils/queryKeys";
import type { UserPreferences } from "../../../types";
import { AUTOFILL_LABELS, CV_UPLOAD_MESSAGES } from "../constants";
import { CharCount } from "../../../components/CharCount";
import { useAuthStore } from "../../../hooks/useStores";
import { LIMITS, contactProblem, longField } from "../../../utils/limits";
import { EditableRow } from "../EditableRow";
import { usePrefs } from "../usePrefs";
import { useEffect } from "react";

export const PROFILE_FIELDS = [
  "name",
  "cv_location",
  "link_linkedin",
  "link_github",
  "link_website",
  "about_me",
  "about_me_from_cv",
] as const satisfies readonly (keyof UserPreferences)[];

const ACCEPTED = ["pdf", "docx", "odt", "txt", "tex"];

/** Why a file cannot be uploaded, or null when it can. */
export function uploadProblem(file: { name: string; size: number }): string | null {
  const ext = file.name.split(".").pop()?.toLowerCase() ?? "";
  if (!ACCEPTED.includes(ext))
    return "Only PDF, Word (.docx), OpenDocument (.odt), .txt, or .tex files are accepted";
  if (file.size > 5 * 1024 * 1024) return "Max 5MB";
  return null;
}

export function CvRow() {
  const queryClient = useQueryClient();
  const fileRef = useRef<HTMLInputElement>(null);
  const { data: cv, isPending: cvLoading } = useQuery({
    queryKey: ["cv"],
    queryFn: cvApi.get,
    retry: false,
  });
  const [uploading, setUploading] = useState(false);
  const [step, setStep] = useState(0);
  const [limit, setLimit] = useState<LimitKind | null>(null);
  const [autofilled, setAutofilled] = useState<string[] | null>(null);
  useEffect(() => {
    if (!uploading) return setStep(0);
    const id = setInterval(
      () => setStep((i) => Math.min(i + 1, CV_UPLOAD_MESSAGES.length - 1)),
      1600,
    );
    return () => clearInterval(id);
  }, [uploading]);

  const onFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    const bad = uploadProblem(file);
    if (bad) return void toast.error(bad);
    setUploading(true);
    try {
      const { autofilled_fields, structured } = await cvApi.upload(file);
      refreshCv(queryClient);
      queryClient.invalidateQueries({ queryKey: PREFERENCES_KEY });
      if (autofilled_fields?.length) setAutofilled(autofilled_fields);
      if (structured?.parse_warnings?.length)
        toast("CV uploaded. Check what we read from it", { duration: 8000 });
      else toast.success("CV uploaded and parsed");
    } catch (err) {
      const detail =
        (err as { response?: { data?: { detail?: string } } }).response?.data?.detail ||
        "Upload failed";
      const kind = limitKindFor(
        (err as { response?: { status?: number } }).response?.status,
        detail,
      );
      toast.error(detail, { duration: kind ? 6000 : undefined });
      if (kind) setLimit(kind);
    } finally {
      setUploading(false);
      e.target.value = "";
    }
  };

  const warnings: string[] = cv?.structured?.parse_warnings ?? [];
  const reviewed = useMutation({
    mutationFn: cvApi.reviewed,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["cv"] }),
    onError: () => void toast.error("Could not save that. Try again."),
  });

  const counts = cv?.structured
    ? `${skillCount(cv.structured.skills)}, ${cv.structured.projects?.length ?? 0} projects, ${cv.structured.experience?.length ?? 0} roles`
    : "";
  const others = (cv?.structured?.other_sections ?? []).map((s) => s.title).join(", ");
  return (
    <>
      <div className="s2-row" data-tour="cv">
        <div className="s2-k">
          Your CV<small>Used to score jobs and write tailored CVs</small>
        </div>
        <div className="s2-v">
          {uploading ? (
            <span>
              <Loader size={14} className="animate-spin" /> {cv ? "Replacing your CV: " : ""}
              {CV_UPLOAD_MESSAGES[step]}
            </span>
          ) : cv ? (
            <>
              {cv.filename}
              <span className="s2-note">
                {" "}
                · {counts}
                {others && `, and ${others}`}
              </span>
            </>
          ) : cvLoading ? (
            <span className="s2-note">Loading...</span>
          ) : (
            <span className="s2-empty">No CV yet. PDF, Word, ODT, TXT or TeX, max 5MB.</span>
          )}
        </div>
        <button
          type="button"
          className="btn btn-secondary"
          disabled={uploading || cvLoading}
          onClick={() => fileRef.current?.click()}
        >
          <Upload size={13} /> {cv ? "Replace" : "Upload"}
        </button>
        <input
          ref={fileRef}
          type="file"
          aria-label="CV file"
          accept=".pdf,.docx,.odt,.txt,.tex"
          style={{ display: "none" }}
          onChange={onFile}
        />
      </div>
      {!uploading && warnings.length > 0 && (
        <div
          className="s2-banner"
          role="alert"
          style={{ flexDirection: "column", alignItems: "flex-start" }}
        >
          Check what we read from your CV. If something is wrong, fix your file and upload it again.
          <ul>
            {warnings.map((w) => (
              <li key={w}>{w}</li>
            ))}
          </ul>
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            disabled={reviewed.isPending}
            onClick={() => reviewed.mutate()}
          >
            I have checked these
          </button>
        </div>
      )}
      {autofilled && (
        <div className="s2-banner" role="status">
          We updated {autofilled.map((f) => AUTOFILL_LABELS[f] || f).join(", ")} from your CV. Role
          and locations stay as you set them unless they were empty.
          <button
            type="button"
            className="btn btn-ghost btn-sm"
            onClick={() => setAutofilled(null)}
          >
            Dismiss
          </button>
        </div>
      )}
      {limit && <LimitContactModal kind={limit} onClose={() => setLimit(null)} />}
    </>
  );
}

/** Notes with a "Tidy up" that proposes a rewrite. Nothing changes unless it is accepted. */
function NotesEditor({ value, onChange }: { value: string; onChange: (v: string) => void }) {
  const [tidied, setTidied] = useState<string | null>(null);
  const tidy = useMutation({
    mutationFn: () => userApi.tidyNotes(value),
    onSuccess: setTidied,
    onError: (e: { response?: { data?: { detail?: string } } }) =>
      toast.error(e.response?.data?.detail || "Could not tidy the notes"),
  });
  return (
    <div>
      <textarea
        className="input"
        aria-label="Your notes"
        rows={6}
        placeholder="e.g. Looking to move from backend into AI engineering. Not interested in pure enterprise Java roles."
        value={value}
        onChange={(e) => onChange(e.target.value)}
      />
      <CharCount value={value} max={LIMITS.notes} />
      {tidied === null ? (
        <button
          type="button"
          className="btn btn-ghost btn-sm"
          disabled={!value.trim() || tidy.isPending}
          onClick={() => tidy.mutate()}
        >
          {tidy.isPending ? "Tidying..." : "Tidy up"}
        </button>
      ) : (
        <div>
          <p className="s2-note">Suggested rewrite. Nothing changes unless you accept.</p>
          <p style={{ whiteSpace: "pre-wrap" }}>{tidied}</p>
          <button
            type="button"
            className="btn btn-primary btn-sm"
            onClick={() => {
              onChange(tidied); // too long shows as a problem, it is not cut
              setTidied(null);
            }}
          >
            Accept
          </button>{" "}
          <button type="button" className="btn btn-ghost btn-sm" onClick={() => setTidied(null)}>
            Discard
          </button>
        </div>
      )}
    </div>
  );
}

/** Skills are stored in groups. Count the skills, as the Account page does. */
function skillCount(skills: unknown[] = []) {
  const groups = skills.filter((s) => typeof s === "object" && s !== null) as {
    items?: unknown[];
  }[];
  if (!groups.length) return `${skills.length} skills`;
  const n = groups.reduce((sum, g) => sum + (g.items?.length ?? 0), 0);
  return `${n + skills.length - groups.length} skills in ${groups.length} groups`;
}

const short = (s: string, n = 90) => (s.length > n ? `${s.slice(0, n).trimEnd()}...` : s);

export function ProfileSection() {
  const { prefs, saveRow } = usePrefs();
  const queryClient = useQueryClient();
  const { user, setUser } = useAuthStore();
  if (!prefs) return <p className="s2-loading">Loading...</p>;
  const links = [prefs.link_linkedin, prefs.link_github, prefs.link_website].filter(Boolean);
  return (
    <div className="s2-card">
      <h2>Profile</h2>
      <CvRow />

      <EditableRow
        id="contact"
        keepDraft
        label="Name and location"
        hint="Printed at the top of your CV. A new CV does not undo your edit. An empty location is left off"
        summary={[prefs.name, prefs.cv_location].filter(Boolean).join(" · ")}
        source={{ name: prefs.name ?? "", cv_location: prefs.cv_location ?? "" }}
        onSave={async (draft) => {
          await saveRow(draft);
          if (user) setUser({ ...user, name: draft.name.trim() });
          refreshCv(queryClient);
        }}
        validate={(draft) =>
          contactProblem(draft, { name: prefs.name ?? "", cv_location: prefs.cv_location ?? "" })
        }
      >
        {({ draft, update }) => (
          <div className="s2-stack">
            <label>
              <span>Name</span>
              <input
                className="input"
                autoComplete="name"
                value={draft.name}
                onChange={(e) => update({ name: e.target.value })}
              />
              <CharCount value={draft.name} max={LIMITS.name} />
            </label>
            <label>
              <span>Location</span>
              <input
                className="input"
                placeholder="Dublin, Ireland"
                value={draft.cv_location}
                onChange={(e) => update({ cv_location: e.target.value })}
              />
              <CharCount value={draft.cv_location} max={LIMITS.cvLocation} />
            </label>
          </div>
        )}
      </EditableRow>

      <EditableRow
        id="links"
        keepDraft
        tourId="links"
        label="Links on your CV"
        hint="Filled from your CV. Leave one empty to keep it off"
        summary={links.length ? links.join(" · ") : null}
        emptyText="No links on your CV"
        source={{
          link_linkedin: prefs.link_linkedin,
          link_github: prefs.link_github,
          link_website: prefs.link_website,
        }}
        onSave={saveRow}
        validate={(draft) =>
          longField(
            draft,
            {
              link_linkedin: prefs.link_linkedin,
              link_github: prefs.link_github,
              link_website: prefs.link_website,
            },
            {
              link_linkedin: ["LinkedIn", LIMITS.link],
              link_github: ["GitHub", LIMITS.link],
              link_website: ["Portfolio", LIMITS.link],
            },
          )
        }
      >
        {({ draft, update }) => (
          <div className="s2-stack">
            {(
              [
                ["link_linkedin", "LinkedIn", "linkedin.com/in/your-name"],
                ["link_github", "GitHub", "github.com/your-name"],
                ["link_website", "Portfolio", "your-site.com"],
              ] as const
            ).map(([key, label, example]) => (
              <label key={key}>
                <span>{label}</span>
                <input
                  className="input"
                  inputMode="url"
                  placeholder={example}
                  value={draft[key] ?? ""}
                  onChange={(e) => update({ [key]: e.target.value })}
                />
                <CharCount value={draft[key] ?? ""} max={LIMITS.link} />
              </label>
            ))}
          </div>
        )}
      </EditableRow>

      <EditableRow
        id="notes"
        keepDraft
        tourId="notes"
        label="Your notes"
        hint="What the rater should know that is not on the CV. A new CV never overwrites this"
        summary={prefs.about_me ? short(prefs.about_me) : null}
        emptyText="No notes yet"
        source={{ about_me: prefs.about_me }}
        onSave={saveRow}
        validate={(draft) =>
          longField(draft, { about_me: prefs.about_me }, { about_me: ["Notes", LIMITS.notes] })
        }
      >
        {({ draft, update }) => (
          <NotesEditor value={draft.about_me} onChange={(about_me) => update({ about_me })} />
        )}
      </EditableRow>

      <EditableRow
        id="from-cv"
        keepDraft
        label="Summary from your CV"
        hint="Parsed from the latest upload and used for rating"
        summary={prefs.about_me_from_cv ? short(prefs.about_me_from_cv) : null}
        emptyText="Upload a CV and the summary appears here"
        source={{ about_me_from_cv: prefs.about_me_from_cv }}
        onSave={saveRow}
        validate={(draft) =>
          longField(
            draft,
            { about_me_from_cv: prefs.about_me_from_cv },
            { about_me_from_cv: ["Summary", LIMITS.notes] },
          )
        }
      >
        {({ draft, update }) => (
          <div>
            <textarea
              className="input"
              aria-label="Summary from your CV"
              rows={5}
              value={draft.about_me_from_cv}
              onChange={(e) => update({ about_me_from_cv: e.target.value })}
            />
            <CharCount value={draft.about_me_from_cv} max={LIMITS.notes} />
          </div>
        )}
      </EditableRow>
    </div>
  );
}
