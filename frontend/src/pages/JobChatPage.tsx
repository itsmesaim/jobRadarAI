import { CharCount } from "../components/CharCount";
import { LIMITS } from "../utils/limits";
import { useEffect, useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { NotFound } from "../components/NotFound";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  ArrowLeft,
  AlertCircle,
  Loader,
  Send,
  Sparkles,
  ExternalLink,
  Bot,
  FileText,
  Download,
  PanelLeft,
  Plus,
  X,
  Copy,
  Check,
  ChevronDown,
} from "lucide-react";
import toast from "react-hot-toast";
import { crawlerApi, jobsApi, userApi } from "../api/index";
import { getErrorDetail } from "../api/client";
import { LimitContactModal, limitKindFor, type LimitKind } from "../components/LimitContactModal";
import { ManualJDModal } from "../components/ManualJDModal";
import { ShortPreview } from "../components/ShortPreview";
import { useAuthStore } from "../hooks/useStores";
import { loadDraft, saveDraft } from "../utils/drafts";
import { useIsMobile } from "../hooks/useIsMobile";
import { FaqRichText } from "../components/FaqRichText";
import { prettyRatedBy, safeHttpUrl, sourceLabel } from "../utils/jobLabels";
import { fullDate, timeAgo } from "../utils/time";
import { CREDITS_REFETCH, creditGate, fmtCredits, refreshCredits } from "../utils/credits";
import { confirmListingOpen } from "../utils/listingCheck";
import { askConfirm } from "../components/askConfirm";
import {
  downloadLabel,
  PreparingNote,
  preparingClass,
  usePackReview,
} from "../components/PackReview";
import { GapsPrep } from "../components/GapsPrep";
import { JobText } from "../components/JobText";
import { KeywordCoverage } from "../components/KeywordCoverage";
import { BulletReview } from "../components/BulletReview";
import type { AiModelCatalogEntry, Job, MasterCvProposal, UserPreferences } from "../types";
import { APP_NAME } from "../config";
import { PREFERENCES_KEY, refreshCv } from "../utils/queryKeys";
import { downloadMessage } from "../utils/downloadMessage";
import { plural } from "../utils/plural";
import { saveRowPrefs } from "./settings/savePrefs";
import "./jobPage.css";

type ChatAction =
  | "make_pack"
  | "download_cv"
  | "download_cover"
  | "copy_pack"
  | "rebuild_pack"
  | "apply"
  | "rerate";

type ChatMsg = {
  role: string;
  content: string;
  at?: string;
  refuse?: boolean;
  answers?: string[];
  grounding?: "passed" | "warning" | "unchecked";
  unsupported_claims?: string[];
  local?: boolean;
  actions?: ChatAction[];
  proposal?: MasterCvProposal;
};

const HELP_CHIPS = [
  {
    label: "Ask a follow-up",
    text: "What should I prioritize to close the gaps on this role?",
  },
  {
    label: "Form questions",
    text: "Here are the application form questions:\n1. \n2. \n",
  },
  {
    label: "CV tips",
    text: "How should I tailor my CV for this role using only what is on my CV?",
  },
  { label: "Cover tips", text: "What should the cover letter emphasize for this job?" },
  { label: "Where to apply", text: "Where do I apply for this job?" },
  { label: `How to use ${APP_NAME}`, text: `How do I use ${APP_NAME}?` },
  { label: "Who built this?", text: `Who built ${APP_NAME}?` },
  { label: `How ${APP_NAME} reads my CV`, text: `How does ${APP_NAME} use my master CV?` },
];

type ChatIntent = "build_pack" | "rerate" | "apply_link" | "chat";

// Only a whole message that is a plain command is answered here. Anything else,
// questions included, goes to the server.
const RERATE =
  /^(please )?(re-?rate|re-?score|rate|score)( (it|this|me|this job|the job))?( again)?( please)?$/;
const APPLY_LINK =
  /^(where|how) (do|can|should) i apply( (for|to) (it|this|this job|the job|this role))?$|^(apply|application) (link|url|page)$|^link to apply$/;
const BUILD_PACK =
  /^(please )?(build|rebuild|make|generate|create|write|draft)( me)?( a| an| my| the)?( tailored| new)? (cv|resume|cover letter|cover|apply pack|pack)( (and|&|\+)( a| my)? (cover letter|cover|cv))?( for me| for this( job| role)?| now)?( please)?$/;

function detectIntent(text: string): ChatIntent {
  const t = text
    .toLowerCase()
    .replace(/[\s.!?]+$/, "")
    .trim();
  if (RERATE.test(t)) return "rerate";
  // Answered locally from job.url, so no LLM call and no re-rate or rebuild.
  if (APPLY_LINK.test(t)) return "apply_link";
  if (BUILD_PACK.test(t)) return "build_pack";
  return "chat";
}

const GAP_LEVEL = /^\[(Essential|Preferred)\]\s*/;

function scoreClass(score: number | null | undefined) {
  if (score == null) return "";
  if (score >= 8) return "";
  if (score >= 6) return " mid";
  return " low";
}

function firstName(name?: string | null) {
  const n = (name || "").trim();
  if (!n) return "You";
  return n.split(/\s+/)[0];
}

function initial(name?: string | null) {
  const n = firstName(name);
  return (n[0] || "Y").toUpperCase();
}

/** Light markdown: **bold**, lines, - bullets. A line that is only bold is a small heading. */
function formatChatText(text: string): ReactNode {
  const lines = text.split("\n");
  return lines.map((raw, i) => {
    const bullet = /^\s*(?:-|\u2022)\s+/.test(raw);
    const line = bullet ? raw.replace(/^\s*(?:-|\u2022)\s+/, "") : raw;
    const heading = /^\s*\*\*[^*]+\*\*\s*$/.test(line) && !bullet;
    const parts: ReactNode[] = [];
    const re = /\*\*(.+?)\*\*/g;
    let last = 0;
    let m: RegExpExecArray | null;
    while ((m = re.exec(line))) {
      if (m.index > last) parts.push(line.slice(last, m.index));
      parts.push(
        <strong key={`${i}-${m.index}`} className="job-chat-strong">
          {m[1]}
        </strong>,
      );
      last = m.index + m[0].length;
    }
    if (last < line.length) parts.push(line.slice(last));
    if (!parts.length) return <div key={i} className="job-chat-gap" aria-hidden />;

    const isNext = /^\s*\*\*Next:\*\*/i.test(line) || /^Next:/i.test(line.trim());
    return (
      <div
        key={i}
        className={`job-chat-line${bullet ? " is-bullet" : ""}${heading ? " is-heading" : ""}${isNext ? " is-next" : ""}`}
      >
        {parts}
      </div>
    );
  });
}

/** The first chat message. The plain page already shows the score and its reasons beside the
 * chat, so only the advanced view, which has no fit panel, gets them written out. */
function buildLocalRatingBrief(job: Job, advanced: boolean): string {
  const score = job.score;
  if (!advanced && score != null && !job.insufficient_info) {
    return job.apply_pack_ready
      ? "Your CV and cover letter for this job are ready. Download them here, or ask me anything about the job."
      : "I have read this job and your CV. Ask me anything, or paste the questions from the application form.";
  }
  if (job.insufficient_info) {
    return `${job.verdict}\n\n**Next:** paste the full description, then tap Re-rate.`;
  }
  if (score == null) {
    return (
      "This job is not rated yet.\n\n" +
      "**Next:** tap Re-rate, then we can walk through fit, CV, and form answers."
    );
  }
  const where = job.company ? ` at ${job.company}` : "";
  const strengths = job.matched_strengths || [];
  const gaps = job.gaps || [];
  const lines = [
    `**Fit ${score}/10** for ${job.title || "this role"}${where}.`,
    "",
    "**Why this score**",
  ];
  if (job.verdict) lines.push(`- ${job.verdict}`);
  if (job.work_rights_note) lines.push(`- ${job.work_rights_note}`);
  if (strengths.length) {
    lines.push("- Strengths:");
    strengths.slice(0, 5).forEach((s) => lines.push(`  - ${s}`));
  } else {
    lines.push("- Strengths: none listed on this rating yet.");
  }
  if (gaps.length) {
    lines.push("- Gaps:");
    gaps.slice(0, 5).forEach((g) => lines.push(`  - ${g}`));
  } else {
    lines.push("- Gaps: none flagged.");
  }
  if (job.apply_pack_ready) {
    lines.push(
      "",
      "**CV + cover:** already built for this rating.",
      "",
      "**Next:** Download CV / cover on the left, or paste employer form questions.",
    );
  } else {
    lines.push(
      "",
      "**Next:** Build CV + cover, ask a follow-up, or paste employer form questions.",
    );
  }
  return lines.join("\n");
}

function MasterCvProposalCard({ proposal }: { proposal: MasterCvProposal }) {
  const queryClient = useQueryClient();
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState(proposal);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [dismissed, setDismissed] = useState(false);

  const submit = async (p: MasterCvProposal) => {
    setBusy(true);
    try {
      if (p.kind === "project") {
        await userApi.addMasterCvProject(p);
        toast.success(`Added “${p.name}” to your CV`);
      } else if (p.kind === "experience") {
        await userApi.addMasterCvExperience(p);
        toast.success(`Added “${p.title}” to your CV`);
      } else if (p.kind === "fact") {
        await userApi.addSkillOverride(p.skill, p.context);
        toast.success(`Saved ${p.skill} to skill overrides`);
        queryClient.invalidateQueries({ queryKey: ["skill-overrides"] });
      } else {
        await userApi.addMasterCvSkills(p);
        toast.success(`Added ${p.items.join(", ")} to your CV skills`);
      }
      refreshCv(queryClient);
      setDone(true);
    } catch (err: unknown) {
      toast.error(getErrorDetail(err) || "Could not update your CV");
    } finally {
      setBusy(false);
    }
  };

  if (done) {
    return (
      <div className="job-chat-proposal-done">
        {proposal.kind === "fact" ? "Saved to skill overrides." : "Added to your CV."}
      </div>
    );
  }

  if (dismissed) {
    return <div className="job-chat-proposal-done">Kept chat-only.</div>;
  }

  if (editing) {
    return (
      <div className="job-chat-proposal-edit">
        {draft.kind === "project" && (
          <>
            <label>
              Name
              <input
                value={draft.name}
                onChange={(e) => setDraft({ ...draft, name: e.target.value })}
              />
            </label>
            <label>
              Description
              <textarea
                rows={2}
                value={draft.description || ""}
                onChange={(e) => setDraft({ ...draft, description: e.target.value })}
              />
            </label>
            <label>
              Technologies (comma separated)
              <input
                value={(draft.technologies || []).join(", ")}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    technologies: e.target.value
                      .split(",")
                      .map((s) => s.trim())
                      .filter(Boolean),
                  })
                }
              />
            </label>
          </>
        )}
        {draft.kind === "experience" && (
          <>
            <label>
              Title
              <input
                value={draft.title}
                onChange={(e) => setDraft({ ...draft, title: e.target.value })}
              />
            </label>
            <label>
              Company
              <input
                value={draft.company || ""}
                onChange={(e) => setDraft({ ...draft, company: e.target.value })}
              />
            </label>
            <div className="job-chat-proposal-row">
              <label>
                Start
                <input
                  placeholder="2022"
                  value={draft.start || ""}
                  onChange={(e) => setDraft({ ...draft, start: e.target.value })}
                />
              </label>
              <label>
                End
                <input
                  placeholder="Present"
                  value={draft.end || ""}
                  onChange={(e) => setDraft({ ...draft, end: e.target.value })}
                />
              </label>
            </div>
            <label>
              Bullets (one per line)
              <textarea
                rows={3}
                value={(draft.bullets || []).join("\n")}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    bullets: e.target.value
                      .split("\n")
                      .map((s) => s.trim())
                      .filter(Boolean),
                  })
                }
              />
            </label>
          </>
        )}
        {draft.kind === "skill" && (
          <>
            <label>
              Category
              <input
                value={draft.category || "Other"}
                onChange={(e) => setDraft({ ...draft, category: e.target.value })}
              />
            </label>
            <label>
              Skills (comma separated)
              <input
                value={draft.items.join(", ")}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    items: e.target.value
                      .split(",")
                      .map((s) => s.trim())
                      .filter(Boolean),
                  })
                }
              />
            </label>
          </>
        )}
        {draft.kind === "fact" && (
          <>
            <label>
              Skill
              <input
                value={draft.skill}
                onChange={(e) => setDraft({ ...draft, skill: e.target.value })}
              />
            </label>
            <label>
              Your experience (in your words)
              <textarea
                rows={2}
                value={draft.context}
                onChange={(e) => setDraft({ ...draft, context: e.target.value })}
              />
            </label>
          </>
        )}
        <div className="job-chat-inline-chips">
          <button
            type="button"
            className="chip chip-primary"
            disabled={busy}
            onClick={() => void submit(draft)}
          >
            Save + Accept
          </button>
          <button
            type="button"
            className="chip"
            onClick={() => {
              setDraft(proposal);
              setEditing(false);
            }}
          >
            Cancel
          </button>
        </div>
      </div>
    );
  }

  return (
    <div className="job-chat-inline-chips">
      <button
        type="button"
        className="chip chip-primary"
        disabled={busy}
        onClick={() => void submit(draft)}
      >
        {proposal.kind === "fact" ? "Save to skill overrides" : "Add to my CV"}
      </button>
      <button type="button" className="chip" onClick={() => setEditing(true)}>
        Edit
      </button>
      <button
        type="button"
        className="chip"
        onClick={() => {
          setDismissed(true);
          toast(
            proposal.kind === "fact"
              ? "Kept chat-only - nothing saved"
              : "Kept in this chat only. Your CV is unchanged.",
          );
        }}
      >
        Keep chat-only
      </button>
    </div>
  );
}

/** A new page for every job: what is still loading for one job (a chat answer, a pack, a
 * score) can then never land on the next one. */
export function JobChatPage() {
  const { jobId = "" } = useParams();
  return <JobChat key={jobId} />;
}

function JobChat() {
  const { jobId = "" } = useParams();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const authUser = useAuthStore((s) => s.user);
  const displayName = firstName(authUser?.name);
  const avatarLetter = initial(authUser?.name);

  const [input, setInput] = useState(() => loadDraft<string>(`chat:${jobId}`) ?? "");
  const [stages, setStages] = useState<
    { id: string; label: string; sub?: string; done?: boolean; active?: boolean }[]
  >([
    { id: "rate", label: "Rate", sub: "Fit score" },
    { id: "draft", label: "Draft CV", sub: "Waiting" },
    { id: "ats", label: "ATS screen", sub: "Waiting" },
    { id: "revise", label: "Revise", sub: "Waiting" },
    { id: "humanize", label: "Humanize", sub: "Optional" },
  ]);
  const [stepOut, setStepOut] = useState(
    '{\n  "hint": "Rating summary loads when the job is ready"\n}',
  );
  const [stepOutputs, setStepOutputs] = useState<Record<string, string>>({});
  const [activeStepId, setActiveStepId] = useState("rate");
  const [limitKind, setLimitKind] = useState<LimitKind | null>(null);
  const [packBusy, setPackBusy] = useState(false);
  const [checkingListing, setCheckingListing] = useState(false);
  const checkingText = checkingListing ? "Checking the job is still open" : null;
  const [showRefuseChips, setShowRefuseChips] = useState(false);
  const [drawerOpen, setDrawerOpen] = useState(false);
  const [sheetOpen, setSheetOpen] = useState(false);
  // Phones show the job or the chat, one at a time. The job comes first.
  const [view, setView] = useState<"job" | "chat">("job");
  // Model pickers, run steps and raw output are for power users: hidden until asked.
  const [advanced, setAdvanced] = useState(() => localStorage.getItem("jr-advanced") === "1");
  const toggleAdvanced = () =>
    setAdvanced((v) => {
      localStorage.setItem("jr-advanced", v ? "0" : "1");
      return !v;
    });
  const [scoreFeedback, setScoreFeedback] = useState<"" | "right" | "high" | "low">("");
  const [fbKind, setFbKind] = useState<"" | "right" | "high" | "low">("");
  const [fbText, setFbText] = useState("");
  const [fbStars, setFbStars] = useState(0);
  const [fbBusy, setFbBusy] = useState(false);
  const [fbReasons, setFbReasons] = useState<string[]>([]);
  const sendScoreFeedback = async () => {
    if (!fbKind) return;
    const lead = {
      right: "Score looks right.",
      high: "Score is too high for me.",
      low: "Score is too low for me.",
    }[fbKind];
    setFbBusy(true);
    try {
      await jobsApi.submitRatingFeedback(
        jobId,
        `${lead}${fbReasons.length ? ` Reason: ${fbReasons.join(", ")}.` : ""} ${fbText.trim()}`.trim(),
        fbStars || (fbKind === "right" ? 5 : 2),
      );
      setScoreFeedback(fbKind);
      toast.success("Thanks. We use this to tune your next scores.");
    } catch {
      toast.error("Could not save that. Try again.");
    } finally {
      setFbBusy(false);
    }
  };
  const [copiedPack, setCopiedPack] = useState(false);
  const [metaOpen, setMetaOpen] = useState(false);
  const [showPasteJd, setShowPasteJd] = useState(false);
  const [pastedJobId, setPastedJobId] = useState<string | null>(null);
  const messagesRef = useRef<HTMLDivElement>(null);

  const isMobileChat = useIsMobile(960);

  const jobQ = useQuery({
    queryKey: ["job-detail", jobId],
    queryFn: () => jobsApi.get(jobId),
    enabled: !!jobId,
  });
  const chatQ = useQuery({
    queryKey: ["job-chat", jobId],
    queryFn: () => jobsApi.getChat(jobId),
    enabled: !!jobId,
  });
  const jobListQ = useQuery({
    queryKey: ["jobs", "chat-rail"],
    queryFn: () => jobsApi.list({ limit: 20 }),
  });
  const prefsQ = useQuery({ queryKey: PREFERENCES_KEY, queryFn: userApi.getPreferences });
  const statusQ = useQuery({
    queryKey: ["crawl-status"],
    queryFn: crawlerApi.status,
    refetchInterval: 60000,
    ...CREDITS_REFETCH,
  });
  const ratingModelsQ = useQuery({
    queryKey: ["ai-models", "rating"],
    queryFn: () => userApi.getAiModels("rating"),
  });
  const packModelsQ = useQuery({
    queryKey: ["ai-models", "apply_pack"],
    queryFn: () => userApi.getAiModels("apply_pack"),
  });

  const prefs = prefsQ.data;
  const job = jobQ.data;
  const applyUrl = safeHttpUrl(job?.url);
  const storedMessages: ChatMsg[] = chatQ.data?.messages || [];
  const usage = statusQ.data;

  const [packAts, setPackAts] = useState<Job["apply_pack_ats"] | null>(null);
  useEffect(() => {
    if (job?.apply_pack_ats) setPackAts(job.apply_pack_ats);
  }, [job?.apply_pack_ats]);

  const ratingBrief = useMemo(
    () => (job ? buildLocalRatingBrief(job, advanced) : ""),
    [job, advanced],
  );

  const messages: ChatMsg[] = useMemo(() => {
    if (storedMessages.length) return storedMessages;
    if (!job || chatQ.isLoading) return [];
    return [
      {
        role: "assistant",
        content: ratingBrief,
        local: true,
        at: "brief",
        actions: job.apply_pack_ready
          ? (["download_cv", "download_cover", "copy_pack"] as ChatAction[])
          : undefined,
      },
    ];
  }, [storedMessages, job, ratingBrief, chatQ.isLoading]);

  const isFull = !!(
    usage?.is_admin ||
    usage?.token_quota_unlimited ||
    usage?.full_access ||
    (usage?.full_access_until && new Date(usage.full_access_until) > new Date())
  );
  const searchesLeft = isFull
    ? 999
    : Math.max(0, (usage?.search_limit ?? 0) - (usage?.searches_used ?? 0));
  const ratingsLeft = isFull
    ? 999
    : Math.max(0, (usage?.rating_limit ?? 0) - (usage?.ratings_used ?? 0));
  const gate = creditGate(usage, isFull);
  const dailyLimit = usage?.daily_token_limit ?? 0;
  const tokensLeft = dailyLimit > 0 ? gate.dailyLeft : null;
  const packsLeft = isFull
    ? 999
    : Math.max(
        0,
        usage?.apply_packs_remaining ??
          (usage?.apply_pack_limit ?? 0) - (usage?.apply_packs_used ?? 0),
      );
  // Until the usage is in, nothing is known to be used up.
  const showLimitWarn =
    !!usage &&
    !isFull &&
    (searchesLeft <= 1 || ratingsLeft <= 2 || gate.nearLimit || packsLeft <= 0);

  // What a pack costs on the user's chosen model, shown before the click (credits only, never a price).
  const [packEst, setPackEst] = useState<number | null>(null);
  // An offer from the admin can pay for the whole pack.
  const packCost =
    ((usage as { free_packs?: number } | undefined)?.free_packs ?? 0) > 0
      ? "free, from an offer"
      : packEst != null
        ? `about ${packEst} credits`
        : null;
  useEffect(() => {
    userApi
      .getAiModels("apply_pack")
      .then((r) => setPackEst(r.chosen?.est_credits ?? null))
      .catch(() => setPackEst(null));
  }, []);

  // Scroll only the message list; scrollIntoView also moves the window and makes mobile jitter.
  useEffect(() => {
    const el = messagesRef.current;
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" });
  }, [messages.length, packBusy, chatQ.isFetching]);

  // On phones the list cannot scroll while the job tab hides it, so go to the newest on opening.
  useEffect(() => {
    const el = messagesRef.current;
    if (el && view === "chat") el.scrollTop = el.scrollHeight;
  }, [view]);

  // Mobile: lock page scroll and use the real nav height so the shell fits exactly.
  useEffect(() => {
    const root = document.documentElement;
    const nav = document.querySelector<HTMLElement>(".nav");
    const sync = () => {
      if (nav) root.style.setProperty("--nav-h", `${nav.offsetHeight}px`);
    };
    root.classList.add("chat-lock");
    sync();
    window.addEventListener("resize", sync);
    return () => {
      root.classList.remove("chat-lock");
      root.style.removeProperty("--nav-h");
      window.removeEventListener("resize", sync);
    };
  }, []);

  const packReady = !!job?.apply_pack_ready;

  useEffect(() => {
    if (job?.score != null) {
      const rateJson = JSON.stringify(
        {
          score: job.score,
          strengths: job.matched_strengths?.slice(0, 5) || [],
          gaps: job.gaps?.slice(0, 5) || [],
          verdict: job.verdict,
        },
        null,
        2,
      );
      setStages((s) =>
        s.map((x) => {
          if (x.id === "rate") {
            return { ...x, done: true, sub: `Scored ${job.score}`, active: !packReady };
          }
          if (packReady) {
            return { ...x, done: true, sub: "Done", active: x.id === "humanize" };
          }
          return x;
        }),
      );
      const packJson = packReady
        ? JSON.stringify(
            {
              status: "complete",
              source: "cached",
              downloads: ["cv.pdf", "cover-letter.pdf"],
              hint: "Pack already built for this rating. Download from the left, or Rebuild to regenerate.",
            },
            null,
            2,
          )
        : null;
      setStepOutputs((prev) => ({
        ...prev,
        rate: rateJson,
        ...(packJson ? { humanize: prev.humanize || packJson } : {}),
      }));
      if (packReady && packJson) {
        setActiveStepId("humanize");
        setStepOut(packJson);
      } else {
        setActiveStepId("rate");
        setStepOut(rateJson);
      }
    }
  }, [job?.score, job?.matched_strengths, job?.gaps, job?.verdict, packReady]);

  const selectStep = (id: string) => {
    setActiveStepId(id);
    setStages((s) => s.map((x) => ({ ...x, active: x.id === id })));
    const stored = stepOutputs[id];
    if (stored) {
      setStepOut(stored);
    } else {
      setStepOut(
        JSON.stringify(
          {
            step: id,
            status: "no output yet",
            hint: "Run Build CV + cover or Re-rate to fill this step.",
          },
          null,
          2,
        ),
      );
    }
    if (isMobileChat) {
      setDrawerOpen(false);
      setSheetOpen(true);
    }
  };

  const downloadCv = async () => {
    try {
      const { overflow, warnings, leftOut } = await jobsApi.downloadApplyPackCv(jobId);
      if (leftOut.length) {
        const n = leftOut.length;
        // In the chat, not a toast: the user needs time to read the lines.
        pushLocalThread("", {
          role: "assistant",
          content:
            `${n} ${n === 1 ? "line was" : "lines were"} left out to fit one page:\n\n` +
            leftOut.map((line) => `- ${line}`).join("\n") +
            "\n\nLines you edited or accepted in the review are never left out.",
          at: new Date().toISOString(),
        });
      }
      if (warnings.length) {
        toast(warnings.slice(0, 3).join(" · "), { duration: 7000 });
      } else if (overflow) {
        toast("CV downloaded (2 pages)");
      } else {
        toast.success("CV downloaded");
      }
    } catch (err) {
      toast.error(downloadMessage("CV", err), { duration: 8000 });
    }
  };

  const downloadCover = async () => {
    try {
      await jobsApi.downloadApplyPackCoverLetter(jobId);
      toast.success("Cover letter downloaded");
    } catch (err) {
      toast.error(downloadMessage("Cover letter", err), { duration: 8000 });
    }
  };

  const {
    gate: reviewFirst,
    downloading,
    openReview,
    reviewModal,
  } = usePackReview(jobId, {
    cv: downloadCv,
    cover: downloadCover,
  });

  const copyPack = async () => {
    try {
      const { brief } = await jobsApi.getBrief(jobId);
      await navigator.clipboard.writeText(brief);
      setCopiedPack(true);
      toast.success("Apply pack copied - paste into ChatGPT / Claude / Grok");
      setTimeout(() => setCopiedPack(false), 2000);
    } catch (err: unknown) {
      const ax = err as { response?: { status?: number; data?: { detail?: string } } };
      const detail = ax.response?.data?.detail;
      if (ax.response?.status === 409 && detail) {
        toast(detail, { duration: 8000 });
      } else {
        toast.error(detail || "Could not copy apply pack");
      }
    }
  };

  const pushLocalThread = (userText: string, assistant: ChatMsg) => {
    const prev = (queryClient.getQueryData(["job-chat", jobId]) as { messages: ChatMsg[] })
      ?.messages;
    const base = prev || [];
    const next = [...base];
    if (userText.trim()) {
      next.push({ role: "user", content: userText, at: new Date().toISOString() });
    }
    next.push(assistant);
    queryClient.setQueryData(["job-chat", jobId], { messages: next });
  };

  const chatMutation = useMutation({
    mutationFn: async (message: string) => {
      const started = Date.now();
      const data = await jobsApi.postChat(jobId, message);
      // Local/FAQ replies are instant - keep a short "thinking" beat so it feels natural
      const minMs = 650 + Math.floor(Math.random() * 450);
      const wait = minMs - (Date.now() - started);
      if (wait > 0) {
        await new Promise((r) => setTimeout(r, wait));
      }
      return data;
    },
    // Spent or refunded either way: re-read the credits so the banner never goes stale.
    onSettled: () => refreshCredits(queryClient),
    onSuccess: (data, message) => {
      queryClient.setQueryData(["job-chat", jobId], { messages: data.messages });
      setShowRefuseChips(!!data.refuse);
      if (data.credits_used)
        toast(`Used ${data.credits_used} credit${data.credits_used === 1 ? "" : "s"}`, {
          duration: 2500,
        });
      if (data.action === "confirm_pack") {
        // Spending an apply pack needs a tap, never a guessed intent.
        const prev = (
          queryClient.getQueryData(["job-chat", jobId]) as { messages: ChatMsg[] } | undefined
        )?.messages;
        if (prev?.length) {
          const next = [...prev];
          const actions: ChatAction[] = packReady
            ? ["download_cv", "download_cover", "rebuild_pack"]
            : ["make_pack"];
          next[next.length - 1] = { ...next[next.length - 1], actions };
          queryClient.setQueryData(["job-chat", jobId], { messages: next });
        }
      }
      if (data.action === "propose_master_cv" && data.proposal) {
        const prev = (
          queryClient.getQueryData(["job-chat", jobId]) as { messages: ChatMsg[] } | undefined
        )?.messages;
        if (prev?.length) {
          const next = [...prev];
          const last = { ...next[next.length - 1], proposal: data.proposal };
          next[next.length - 1] = last;
          queryClient.setQueryData(["job-chat", jobId], { messages: next });
        }
      }
      if (data.answers?.length) {
        setStepOut(JSON.stringify({ answers: data.answers }, null, 2));
        setStages((s) =>
          s.map((x) => ({
            ...x,
            active: x.id === "ats",
            sub: x.id === "ats" ? "Form answers" : x.sub,
          })),
        );
      }
    },
    onError: (err: any, message: string) => {
      // Keep the question, unless the user has already started typing another one.
      setInput((typed) => typed || message);
      const status = err?.response?.status;
      const detail = err?.response?.data?.detail;
      if (status === 429 && typeof detail === "string") {
        setLimitKind(limitKindFor(status, detail));
        toast.error(detail);
        return;
      }
      // Soft retry - not a roast
      pushLocalThread(message, {
        role: "assistant",
        content: "Couldn't finish that reply just now. Please try again in a moment.",
        at: new Date().toISOString(),
      });
      setShowRefuseChips(false);
    },
  });

  // The question being typed, or the one on its way, survives an expired login.
  const unsent = input || (chatMutation.isPending ? chatMutation.variables : "");
  useEffect(() => saveDraft(`chat:${jobId}`, unsent || null), [jobId, unsent]);

  const rateMutation = useMutation({
    mutationFn: () => jobsApi.rateOne(jobId),
    onSuccess: () => {
      toast.success("Rated");
      queryClient.invalidateQueries({ queryKey: ["job-detail", jobId] });
      queryClient.invalidateQueries({ queryKey: ["jobs"] });
      queryClient.invalidateQueries({ queryKey: ["crawl-status"] });
      queryClient.invalidateQueries({ queryKey: ["job-chat", jobId] });
      setStages((s) =>
        s.map((x) =>
          x.id === "rate" ? { ...x, done: true, active: true, sub: "Just refreshed" } : x,
        ),
      );
    },
    onError: (err: any) => {
      const detail = err?.response?.data?.detail || "Rating failed";
      toast.error(detail);
      setLimitKind(limitKindFor(err?.response?.status, String(detail)));
    },
  });

  const prefsMutation = useMutation({
    mutationFn: (patch: Partial<UserPreferences>) => saveRowPrefs(patch),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: PREFERENCES_KEY });
      toast.success("Model updated");
    },
    onError: () => toast.error("Could not update model"),
  });

  const send = (preset?: string) => {
    const text = (preset ?? input).trim();
    if (!text || chatMutation.isPending || packBusy || rateMutation.isPending) return;
    if (!preset && text.length > LIMITS.chat) return; // the counter says why
    if (!preset) setInput("");
    setShowRefuseChips(false);

    const intent = detectIntent(text);
    if (intent === "build_pack") {
      if (packReady) {
        pushLocalThread(text, {
          role: "assistant",
          content:
            "Your **CV + cover letter** for this rating are already ready.\n\n" +
            "Use the buttons below, or open **Tools** anytime for the same downloads.\n\n" +
            "**Next:** download the PDFs, or paste employer form questions.",
          at: new Date().toISOString(),
          actions: ["download_cv", "download_cover", "copy_pack", "rebuild_pack"],
        });
        return;
      }
      pushLocalThread(text, {
        role: "assistant",
        content:
          "I can make a tailored **CV and cover letter** for this job. " +
          "It uses one of your daily apply packs.\n\n" +
          "**Next:** tap Make my CV and cover letter to start.",
        at: new Date().toISOString(),
        actions: ["make_pack"],
      });
      return;
    }
    if (intent === "apply_link") {
      pushLocalThread(text, {
        role: "assistant",
        content: applyUrl
          ? "Use the **Apply here** button below to open the employer's page. Nothing was re-rated or rebuilt.\n\n" +
            "**Next:** build the CV + cover if you have not yet, then apply."
          : "This listing has no apply link saved. Open it from the source you found it on.",
        at: new Date().toISOString(),
        actions: applyUrl ? ["apply"] : undefined,
      });
      return;
    }
    if (intent === "rerate") {
      // Rating spends credits, so it always takes a tap.
      pushLocalThread(text, {
        role: "assistant",
        content:
          job?.score != null
            ? `This job is already rated **${job.score}/10**. Nothing was spent.\n\n` +
              "Re-rating uses one of your daily ratings and only changes the result if you updated your CV, preferences or model since.\n\n" +
              "**Next:** re-rate only if one of those changed, otherwise ask a follow-up."
            : "This job is not rated yet. Nothing was spent.\n\n" +
              "**Next:** tap Rate this job. It uses one of your daily ratings.",
        at: new Date().toISOString(),
        actions: ["rerate"],
      });
      return;
    }
    chatMutation.mutate(text);
  };

  const runPack = async (confirmLow = false, regenerate = false) => {
    if (packBusy) return;
    const score = job?.score ?? 0;
    const thin = !!job?.insufficient_info;
    if (score < 6 && !confirmLow) {
      const ok = await askConfirm({
        title: thin ? "This job has no score" : `This job scores ${score}/10 for you`,
        body: thin
          ? "The post says too little to judge the fit. Make a tailored CV and cover letter anyway? It uses one of today's apply packs."
          : "That is a weak match. Make a tailored CV and cover letter anyway? It uses one of today's apply packs.",
        yes: "Make it anyway",
      });
      if (!ok) return;
      confirmLow = true;
    }
    const forceRegen = regenerate || !packReady;
    // Busy before the check: it can take many seconds.
    setPackBusy(true);
    if (forceRegen) {
      setCheckingListing(true);
      const go = await confirmListingOpen(jobId);
      setCheckingListing(false);
      if (!go) {
        setPackBusy(false);
        return;
      }
    }
    const order = ["rate", "draft", "ats", "revise", "humanize"];
    setStages((s) =>
      s.map((x) => ({
        ...x,
        active: x.id === "draft",
        done: x.id === "rate" ? true : false,
        sub: x.id === "draft" ? "In progress" : x.id === "rate" ? x.sub || "Scored" : "Waiting",
      })),
    );
    selectStep("draft");
    try {
      const { ats, credits_used } = await jobsApi.streamApplyPack(
        jobId,
        (ev) => {
          const stage = ev.stage;
          const map: Record<string, string> = {
            gathering: "draft",
            drafting: "draft",
            screening: "ats",
            revising: "revise",
            humanize: "humanize",
            brief: "humanize",
            packaging: "humanize",
          };
          const id = map[stage] || "draft";
          const payload = JSON.stringify(
            { stage, messages: ev.messages || [], at: new Date().toISOString() },
            null,
            2,
          );
          setStepOutputs((prev) => ({ ...prev, [id]: payload }));
          setActiveStepId(id);
          setStepOut(payload);
          setStages((s) =>
            s.map((x) => {
              const xi = order.indexOf(x.id);
              const ai = order.indexOf(id);
              return {
                ...x,
                active: x.id === id,
                done: xi >= 0 && ai >= 0 ? xi < ai : x.done,
                sub:
                  x.id === id
                    ? "In progress"
                    : xi < ai
                      ? "Done"
                      : x.id === "rate"
                        ? x.sub
                        : "Waiting",
              };
            }),
          );
        },
        forceRegen,
        "all",
        "",
        confirmLow || score < 6,
      );
      const finalJson = JSON.stringify(
        {
          status: "complete",
          ats: ats || null,
          downloads: ["cv.pdf", "cover-letter.pdf"],
        },
        null,
        2,
      );
      setStepOutputs((prev) => ({
        ...prev,
        humanize: finalJson,
        revise: prev.revise || finalJson,
      }));
      setActiveStepId("humanize");
      setStepOut(finalJson);
      setStages((s) =>
        s.map((x) => ({
          ...x,
          done: true,
          active: x.id === "humanize",
          sub: "Done",
        })),
      );
      if (ats) setPackAts(ats);
      const unaudited = !!ats?.unaudited;
      const needsInput = (ats?.user_questions || []).length > 0;
      const used = credits_used
        ? `. Used ${credits_used} credit${credits_used === 1 ? "" : "s"}`
        : "";
      if (unaudited) {
        toast(`Apply pack ready, ATS screen did not finish (unaudited)${used}`, {
          duration: 7000,
        });
      } else if ((ats?.warnings || []).length > 0) {
        toast(`Apply pack ready, read the warnings before you send it${used}`, { duration: 8000 });
      } else if (needsInput) {
        toast(`Apply pack ready, some items need your input${used}`, {
          duration: 6000,
        });
      } else {
        toast.success(`Apply pack ready - download CV and cover below${used}`);
      }
      queryClient.invalidateQueries({ queryKey: ["job-detail", jobId] });
      queryClient.invalidateQueries({ queryKey: ["crawl-status"] });
      const qLines = (ats?.user_questions || [])
        .slice(0, 6)
        .map((q) => `- ${q}`)
        .join("\n");
      pushLocalThread("", {
        role: "assistant",
        content:
          (unaudited
            ? "**CV + cover letter are ready (ATS unaudited).** The screen did not finish, so treat alignment as unchecked.\n\n"
            : "**CV + cover letter are ready.**\n\n") +
          (ats?.warnings || []).map((w) => `**Check before sending:** ${w}\n\n`).join("") +
          (qLines ? `**Needs your input:**\n${qLines}\n\n` : "") +
          "Download below (same files stay in **Tools** whenever you need them).\n\n" +
          "**Next:** Apply here when you are happy with the pack.",
        at: new Date().toISOString(),
        actions: ["download_cv", "download_cover", "copy_pack"],
      });
    } catch (err: any) {
      const detail = err?.message || err?.response?.data?.detail || "Apply pack failed";
      const failJson = JSON.stringify({ status: "failed", detail: String(detail) }, null, 2);
      setStepOutputs((prev) => ({ ...prev, [activeStepId]: failJson }));
      setStepOut(failJson);
      toast.error(String(detail));
      setLimitKind(limitKindFor(err?.response?.status, String(detail)));
      setStages((s) => s.map((x) => (x.active ? { ...x, sub: "Failed", active: true } : x)));
    } finally {
      setPackBusy(false);
    }
  };

  const ratingModels: AiModelCatalogEntry[] = ratingModelsQ.data?.models || [];
  const packModels: AiModelCatalogEntry[] = packModelsQ.data?.models || [];

  const ratingValue = useMemo(() => {
    if (!prefs?.rating_provider) return "";
    return `${prefs.rating_provider}::${prefs.rating_model || ""}`;
  }, [prefs]);
  const packValue = useMemo(() => {
    if (!prefs?.apply_pack_provider) return "";
    return `${prefs.apply_pack_provider}::${prefs.apply_pack_model || ""}`;
  }, [prefs]);

  const pasteJdModal = showPasteJd && (
    <ManualJDModal
      canRate={!usage || isFull || ratingsLeft > 0}
      ratingsRemaining={ratingsLeft}
      onLimitReached={setLimitKind}
      onClose={() => {
        setShowPasteJd(false);
        if (pastedJobId) {
          const id = pastedJobId;
          setPastedJobId(null);
          navigate(`/jobs/${id}`);
        }
      }}
      onAdded={(id) => {
        setPastedJobId(id ?? null);
        queryClient.invalidateQueries({ queryKey: ["jobs"] });
        queryClient.invalidateQueries({ queryKey: ["crawl-status"] });
      }}
    />
  );

  if (jobQ.isError) {
    const status = (jobQ.error as { response?: { status?: number } })?.response?.status;
    const notMine = status === 404 || status === 400;
    return (
      <div className="page-shell">
        {notMine ? (
          <NotFound
            title="Job not found"
            homeLabel="Back to jobs"
            extra={
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => setShowPasteJd(true)}
              >
                Paste the job description to add it
              </button>
            }
          >
            We could not find this job. The link may be wrong, or the job may have been removed. Job
            links are private to the account that added them.
          </NotFound>
        ) : (
          <>
            <p>Couldn&apos;t load this job.</p>
            <button type="button" onClick={() => jobQ.refetch()}>
              Try again
            </button>
            <Link to="/">Back to jobs</Link>
          </>
        )}
        {pasteJdModal}
      </div>
    );
  }

  const score = job?.score;

  const modelsFields = (
    <>
      <label>
        Rating model
        <select
          value={ratingValue}
          disabled={!prefs}
          onChange={(e) => {
            const v = e.target.value;
            if (!v) {
              prefsMutation.mutate({ rating_provider: "", rating_model: "" });
              return;
            }
            const [provider, model] = v.split("::");
            prefsMutation.mutate({ rating_provider: provider, rating_model: model });
          }}
        >
          <option value="">App default</option>
          {ratingModels.map((m) => (
            <option key={`${m.provider}::${m.model}`} value={`${m.provider}::${m.model}`}>
              {m.label}
            </option>
          ))}
        </select>
      </label>
      <label>
        Apply-pack model
        <select
          value={packValue}
          disabled={!prefs}
          onChange={(e) => {
            const v = e.target.value;
            if (!v) {
              prefsMutation.mutate({ apply_pack_provider: "", apply_pack_model: "" });
              return;
            }
            const [provider, model] = v.split("::");
            prefsMutation.mutate({
              apply_pack_provider: provider,
              apply_pack_model: model,
            });
          }}
        >
          <option value="">App default</option>
          {packModels.map((m) => (
            <option key={`${m.provider}::${m.model}`} value={`${m.provider}::${m.model}`}>
              {m.label}
            </option>
          ))}
        </select>
      </label>
    </>
  );

  const packButton = (
    <button
      type="button"
      className={`btn btn-primary${preparingClass(downloading)}`}
      disabled={packBusy || downloading !== null}
      onClick={() => void (packReady ? reviewFirst("cv") : runPack(false, false))}
    >
      {packBusy || downloading ? (
        <Loader size={14} className="animate-spin" />
      ) : (
        <Sparkles size={14} />
      )}
      {packBusy
        ? (checkingText ?? "Writing your CV...")
        : downloading
          ? "Preparing PDF..."
          : packReady
            ? "Download my CV"
            : "Make my CV and cover letter"}
    </button>
  );

  const fitBlock = (
    <>
      <h2>How you fit</h2>
      {score != null && score > 0 ? (
        <>
          <div className="jp-fit-head">
            <p className={`jp-score${scoreClass(score)}`} aria-label={`Score ${score} out of 10`}>
              {score}
              <span>/10</span>
            </p>
            {job?.verdict && <p className="jp-verdict">{job.verdict}</p>}
          </div>
          {job?.score_outdated && (
            <p className="jp-verdict">
              Scored with your old CV.{" "}
              <button
                type="button"
                className="chip"
                disabled={rateMutation.isPending}
                onClick={() => rateMutation.mutate()}
              >
                Score again
              </button>
            </p>
          )}
          {isMobileChat && packButton}
          <div className="jp-reasons">
            {!!job?.matched_strengths?.length && (
              <section>
                <h3>What fits</h3>
                <ul>
                  {job.matched_strengths.slice(0, 5).map((t) => (
                    <li key={t} className="is-have">
                      <Check size={16} aria-hidden />
                      <span>{t}</span>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            {!!job?.gaps?.length && (
              <section>
                <h3>Worth checking</h3>
                <ul>
                  {job.gaps.slice(0, 5).map((t) => (
                    <li key={t} className="is-gap">
                      <AlertCircle size={16} aria-hidden />
                      <span>
                        {t.replace(GAP_LEVEL, "")}
                        {/^\[Essential\]/.test(t) && <em>Must have</em>}
                      </span>
                    </li>
                  ))}
                </ul>
              </section>
            )}
          </div>
          <div className="job-fit-feedback">
            <strong>Is this score off?</strong>
            {scoreFeedback ? (
              <span className="job-fit-thanks">
                Thanks, noted. This tunes your next scores.{" "}
                <button type="button" className="dn-link" onClick={() => setScoreFeedback("")}>
                  Change
                </button>
              </span>
            ) : (
              <>
                <div className="job-fit-feedback-btns">
                  {(
                    [
                      ["right", "About right"],
                      ["high", "Too high"],
                      ["low", "Too low"],
                    ] as const
                  ).map(([k, label]) => (
                    <button
                      key={k}
                      type="button"
                      aria-pressed={fbKind === k}
                      className="btn btn-secondary job-fit-btn"
                      onClick={() => {
                        setFbKind(k);
                        setFbReasons([]);
                      }}
                    >
                      {label}
                    </button>
                  ))}
                </div>
                {fbKind && (
                  <div className="job-fit-note">
                    <label htmlFor="fb-note">
                      {fbKind === "right"
                        ? "Anything we got especially right? (optional)"
                        : "What did we get wrong or miss? Be specific, we learn from it."}
                    </label>
                    {fbKind !== "right" && (
                      <div className="job-fit-reasons" role="group" aria-label="What was wrong">
                        {(fbKind === "high"
                          ? [
                              "Too senior for me",
                              "Wrong location",
                              "Wrong field",
                              "Salary too low",
                              "Other",
                            ]
                          : [
                              "Missed a skill I have",
                              "Missed my experience",
                              "Location is fine",
                              "Other",
                            ]
                        ).map((x) => (
                          <button
                            key={x}
                            type="button"
                            aria-pressed={fbReasons.includes(x)}
                            className={`job-fit-reason${fbReasons.includes(x) ? " is-on" : ""}`}
                            onClick={() =>
                              setFbReasons((cur) =>
                                cur.includes(x) ? cur.filter((y) => y !== x) : [...cur, x],
                              )
                            }
                          >
                            {x}
                          </button>
                        ))}
                      </div>
                    )}
                    <textarea
                      id="fb-note"
                      rows={3}
                      value={fbText}
                      onChange={(e) => setFbText(e.target.value)}
                      placeholder="For example: this role needs 8 years, I have 3"
                    />
                    <div className="job-fit-stars" role="group" aria-label="Rate this score">
                      {[1, 2, 3, 4, 5].map((n) => (
                        <button
                          key={n}
                          type="button"
                          aria-label={`${n} star${n === 1 ? "" : "s"}`}
                          aria-pressed={fbStars >= n}
                          className={fbStars >= n ? "is-on" : ""}
                          onClick={() => setFbStars(n)}
                        >
                          ★
                        </button>
                      ))}
                      <span>How useful was this rating?</span>
                    </div>
                    <button
                      type="button"
                      className="btn btn-primary job-fit-btn"
                      disabled={fbBusy}
                      onClick={() => void sendScoreFeedback()}
                    >
                      {fbBusy ? "Saving..." : "Send feedback"}
                    </button>
                  </div>
                )}
              </>
            )}
          </div>
        </>
      ) : (
        <div className="jp-unscored">
          {job?.insufficient_info ? (
            <>
              <strong>Not enough info to score</strong>
              <p>{job.verdict}</p>
            </>
          ) : job ? (
            <>
              <p>Not scored yet. Scoring compares this job with your CV, line by line.</p>
              <button
                type="button"
                className="btn btn-primary"
                disabled={rateMutation.isPending}
                onClick={() => rateMutation.mutate()}
              >
                {rateMutation.isPending && <Loader size={14} className="animate-spin" />}
                Score this job
              </button>
            </>
          ) : (
            <p>Loading...</p>
          )}
          {isMobileChat && job && packButton}
        </div>
      )}
    </>
  );
  const posted = job?.posted_at_actual || job?.crawled_at;
  const facts = [
    job?.company,
    job?.location,
    job?.salary_text,
    posted &&
      `${job?.posted_at_actual ? "Posted" : "Found"} ${timeAgo(posted)} on ${sourceLabel(job!.source)}`,
  ].filter((f): f is string => !!f);
  const showFit = () => (advanced ? setSheetOpen(true) : setView("job"));

  return (
    <div
      className={`job-chat-shell${drawerOpen || sheetOpen ? " has-overlay" : ""}${advanced ? "" : ` is-simple is-${view}`}`}
    >
      <header className="job-chat-bar">
        <button type="button" className="job-chat-back" onClick={() => navigate("/")}>
          <ArrowLeft size={18} />
          <span className="job-chat-back-label">Jobs</span>
        </button>
        <div className="job-chat-heading">
          <h1>{jobQ.isLoading ? "Loading…" : job?.title || "Job"}</h1>
          {job && (
            <p className="job-chat-heading-meta">
              {facts.map((fact) => (
                <span key={fact}>{fact}</span>
              ))}
            </p>
          )}
        </div>
        {score != null && (
          <button
            type="button"
            className={`job-chat-score${scoreClass(score)}`}
            onClick={showFit}
            aria-label={`Fit ${score} out of 10. Show how you fit`}
          >
            {score}/10
          </button>
        )}
        {!advanced && !isMobileChat && packButton}
        {applyUrl ? (
          <a
            className={`btn ${advanced ? "btn-primary" : "btn-secondary"} job-chat-apply job-chat-apply--desktop`}
            href={applyUrl}
            target="_blank"
            rel="noopener noreferrer"
          >
            <ExternalLink size={14} />
            <span className="job-chat-apply-label">Apply here</span>
          </a>
        ) : null}
        <button
          type="button"
          className="job-chat-menu-btn"
          aria-label="Open tools: other jobs, downloads, scoring"
          onClick={() => {
            setSheetOpen(false);
            setDrawerOpen(true);
          }}
        >
          <PanelLeft size={20} />
          <span className="job-chat-menu-label">Tools</span>
        </button>
      </header>

      {!advanced && (
        <div className="jp-tabs" role="tablist" aria-label="This job">
          {(
            [
              ["job", "Job and fit"],
              ["chat", "Chat"],
            ] as const
          ).map(([id, label]) => (
            <button
              key={id}
              type="button"
              role="tab"
              aria-selected={view === id}
              onClick={() => setView(id)}
            >
              {label}
            </button>
          ))}
        </div>
      )}

      {job && (
        <div className="job-chat-meta-wrap">
          <button
            type="button"
            className="job-chat-meta-toggle"
            aria-expanded={metaOpen}
            onClick={() => setMetaOpen((v) => !v)}
          >
            {metaOpen ? "Hide source & timing" : "Show source & timing"}
            <ChevronDown
              size={14}
              style={{
                transform: metaOpen ? "rotate(180deg)" : "none",
                transition: "transform 0.15s",
              }}
            />
          </button>
          {metaOpen && (
            <div className="job-chat-meta-strip" aria-label="Job source and timing">
              <span className="job-chat-meta-pill is-source">{sourceLabel(job.source)}</span>
              {job.crawled_at && (
                <span className="job-chat-meta-pill" title={fullDate(job.crawled_at)}>
                  Pulled {timeAgo(job.crawled_at)}
                </span>
              )}
              {job.rated_at && (
                <span className="job-chat-meta-pill" title={fullDate(job.rated_at)}>
                  Rated {timeAgo(job.rated_at)}
                </span>
              )}
              {job.rated_by_model && (
                <span className="job-chat-meta-pill" title={job.rated_by_model}>
                  {prettyRatedBy(job.rated_by_model)}
                </span>
              )}
            </div>
          )}
        </div>
      )}

      {showLimitWarn && (
        <div className="dash-limit-warning job-chat-limit" role="status">
          <AlertCircle size={14} />
          <div className="dash-limit-warning-copy">
            <strong>Running low</strong>
            <span>
              {[
                searchesLeft <= 1 ? `${plural(searchesLeft, "search", "searches")} left` : null,
                ratingsLeft <= 2 ? `${plural(ratingsLeft, "rating")} left` : null,
                gate.nearLimit && tokensLeft != null ? `${fmtCredits(tokensLeft)} left` : null,
                packsLeft <= 0 ? "Not enough credits for a tailored CV" : null,
              ]
                .filter(Boolean)
                .join(" · ")}
            </span>
          </div>
          <button
            type="button"
            className="btn btn-ghost"
            onClick={() => setLimitKind(tokensLeft === 0 ? "token_daily" : "rating")}
          >
            Request more
          </button>
        </div>
      )}

      {advanced && <div className="job-chat-models job-chat-models--desktop">{modelsFields}</div>}

      {(drawerOpen || sheetOpen) && (
        <button
          type="button"
          className="job-chat-scrim"
          aria-label="Close panel"
          onClick={() => {
            setDrawerOpen(false);
            setSheetOpen(false);
          }}
        />
      )}

      <div className="job-chat-grid">
        <aside className={`job-chat-rail${drawerOpen ? " is-open" : ""}`}>
          <div className="job-chat-drawer-head">
            <strong>Tools</strong>
            <button
              type="button"
              className="job-chat-drawer-close"
              aria-label="Close menu"
              onClick={() => setDrawerOpen(false)}
            >
              <X size={18} />
            </button>
          </div>
          <button
            type="button"
            className="btn btn-secondary job-chat-paste-jd"
            onClick={() => setShowPasteJd(true)}
          >
            <Plus size={14} /> Add another job
          </button>
          <h2>Jobs</h2>
          <div className="job-chat-siblings">
            {(jobListQ.data?.jobs || []).map((j) => (
              <button
                key={j.id}
                type="button"
                className={`job-chat-sibling${j.id === jobId ? " is-selected" : ""}`}
                onClick={() => {
                  if (j.id === jobId) {
                    setDrawerOpen(false);
                    return;
                  }
                  setDrawerOpen(false);
                  navigate(`/jobs/${j.id}`);
                }}
              >
                <div className="job-chat-sibling-title">{j.title}</div>
                <div className="job-chat-sibling-sub">
                  {j.score != null
                    ? `${j.score}/10`
                    : j.insufficient_info
                      ? "Not enough info"
                      : "Not rated"}
                  {j.company ? ` · ${j.company}` : ""}
                </div>
              </button>
            ))}
            {jobListQ.isLoading && <p className="job-chat-rail-hint">Loading jobs…</p>}
          </div>
          {advanced && (
            <div className="job-chat-models job-chat-models--drawer">{modelsFields}</div>
          )}
          {(packAts?.warnings || []).length > 0 && (
            <div className="job-chat-ats-panel is-unaudited" role="alert">
              {packAts!.warnings!.map((w) => (
                <p key={w}>{w}</p>
              ))}
            </div>
          )}
          {packAts && <KeywordCoverage ats={packAts} />}
          {packAts && <GapsPrep ats={packAts} />}
          {packAts && <BulletReview ats={packAts} />}
          {packAts &&
            (packAts.unaudited || (packAts.user_questions || []).length > 0) &&
            (advanced || (packAts.user_questions || []).length > 0) && (
              <div className={`job-chat-ats-panel${packAts.unaudited ? " is-unaudited" : ""}`}>
                {packAts.unaudited && (
                  <div className="job-chat-ats-row">
                    <span className="job-chat-ats-badge">Unaudited</span>
                    <span>ATS screen did not finish</span>
                  </div>
                )}
                {(packAts.user_questions || []).length > 0 && (
                  <div className="job-chat-ats-row">
                    <span className="job-chat-ats-list-label">Needs your input</span>
                    <ul className="job-chat-ats-list">
                      {(packAts.user_questions || []).slice(0, 8).map((q, i) => (
                        <li key={i}>{q}</li>
                      ))}
                    </ul>
                  </div>
                )}
              </div>
            )}
          {advanced && <h2>Run steps</h2>}
          {advanced && <p className="job-chat-rail-hint">Tap a step to inspect its output</p>}
          {(advanced ? stages : []).map((s) => (
            <button
              key={s.id}
              type="button"
              className={`job-chat-step${activeStepId === s.id ? " is-active" : ""}${s.done ? " is-done" : ""}`}
              onClick={() => selectStep(s.id)}
            >
              <span className={`job-chat-dot${s.done ? " done" : s.active ? " run" : " wait"}`} />
              <div>
                <div className="job-chat-step-label">{s.label}</div>
                {s.sub && <div className="job-chat-step-sub">{s.sub}</div>}
              </div>
            </button>
          ))}
          <div className="job-chat-actions">
            {applyUrl ? (
              <a
                className="btn btn-primary job-chat-apply-drawer"
                href={applyUrl}
                target="_blank"
                rel="noopener noreferrer"
              >
                <ExternalLink size={14} /> Apply here
              </a>
            ) : null}
            <button
              type="button"
              className="btn btn-secondary"
              disabled={rateMutation.isPending}
              onClick={() => rateMutation.mutate()}
            >
              {rateMutation.isPending ? <Loader size={14} className="animate-spin" /> : null}
              {job && job.score == null && !job.insufficient_info
                ? "Score this job"
                : "Score again"}
            </button>
            {(job?.score ?? 0) > 0 && (
              <button type="button" className="btn btn-secondary" onClick={() => void copyPack()}>
                {copiedPack ? <Check size={14} /> : <Copy size={14} />}
                {copiedPack ? "Copied" : "Copy pack"}
              </button>
            )}
            {packReady ? (
              <>
                <button
                  type="button"
                  className={`btn btn-primary${preparingClass(downloading)}`}
                  disabled={downloading !== null}
                  onClick={() => void reviewFirst("cv")}
                >
                  {downloading === "cv" ? (
                    <Loader size={14} className="animate-spin" />
                  ) : (
                    <FileText size={14} />
                  )}{" "}
                  {downloadLabel(downloading, "cv", "Download CV")}
                </button>
                <button
                  type="button"
                  className={`btn btn-primary${preparingClass(downloading)}`}
                  disabled={downloading !== null}
                  onClick={() => void reviewFirst("cover")}
                >
                  {downloading === "cover" ? (
                    <Loader size={14} className="animate-spin" />
                  ) : (
                    <Download size={14} />
                  )}{" "}
                  {downloadLabel(downloading, "cover", "Download cover")}
                </button>
                <button type="button" className="btn btn-secondary" onClick={openReview}>
                  Review lines
                </button>
                <PreparingNote downloading={downloading} />
                <button
                  type="button"
                  className="btn btn-secondary"
                  disabled={packBusy}
                  onClick={() => void runPack(false, true)}
                >
                  {packBusy ? (
                    <Loader size={14} className="animate-spin" />
                  ) : (
                    <Sparkles size={14} />
                  )}
                  {checkingText ?? "Rebuild CV + cover"}
                </button>
              </>
            ) : (
              <button
                type="button"
                className="btn btn-primary"
                disabled={packBusy}
                onClick={() => void runPack(false, false)}
              >
                {packBusy ? <Loader size={14} className="animate-spin" /> : <Sparkles size={14} />}
                {checkingText ?? "Build CV + cover"}
                {packCost && <span className="pack-cost">· {packCost}</span>}
              </button>
            )}
          </div>
        </aside>

        <section className="job-chat-thread">
          <div className="job-chat-hello">
            {advanced ? (
              <>
                Ask about <strong>{job?.title || "this job"}</strong>
                {job?.company ? ` at ${job.company}` : ""}
                <button
                  type="button"
                  className="job-chat-details-btn"
                  onClick={() => setSheetOpen(true)}
                >
                  Run output
                </button>
              </>
            ) : (
              <h2>Ask about this job</h2>
            )}
          </div>
          {advanced && (
            <div className="job-chat-quickbar" role="toolbar" aria-label="Job shortcuts">
              <button type="button" onClick={() => setSheetOpen(true)}>
                Run output
              </button>
              <button type="button" onClick={() => setDrawerOpen(true)}>
                Tools
              </button>
            </div>
          )}
          <div className="job-chat-messages" ref={messagesRef}>
            {messages.map((m, i) => {
              const isUser = m.role === "user";
              return (
                <div
                  key={`${m.at || i}-${i}`}
                  className={`job-chat-row ${isUser ? "is-user" : "is-bot"}`}
                >
                  <div className={`job-chat-avatar ${isUser ? "is-user" : "is-bot"}`} aria-hidden>
                    {isUser ? avatarLetter : <Bot size={16} />}
                  </div>
                  <div
                    className={`job-chat-bubble ${isUser ? "is-user" : "is-bot"}${m.refuse ? " is-refuse" : ""}${m.local ? " is-brief" : ""}`}
                  >
                    <div className="job-chat-who">
                      {isUser ? displayName : APP_NAME}
                      {m.local && advanced ? " · rating summary" : ""}
                    </div>
                    <div className="job-chat-body">
                      {isUser ? formatChatText(m.content) : <FaqRichText text={m.content} />}
                    </div>
                    {!isUser && !!m.answers?.length && (
                      <ol className="job-chat-answers">
                        {m.answers.map((a, j) => (
                          <li key={j}>{a}</li>
                        ))}
                      </ol>
                    )}
                    {!isUser && m.grounding === "warning" && (
                      <div className="job-chat-grounding is-warning" role="note">
                        <strong>Check before sending.</strong> These claims were not found in your
                        CV or the job description:
                        <ul>
                          {(m.unsupported_claims || []).map((c, j) => (
                            <li key={j}>{c}</li>
                          ))}
                        </ul>
                      </div>
                    )}
                    {!isUser && m.grounding === "unchecked" && (
                      <div className="job-chat-grounding" role="note">
                        These answers were not fact-checked. Compare them with your CV before
                        sending.
                      </div>
                    )}
                    {m.proposal && <MasterCvProposalCard proposal={m.proposal} />}
                    {!!m.actions?.length && (
                      <div className="job-chat-inline-chips">
                        {m.actions.includes("apply") && applyUrl && (
                          <a
                            className="chip chip-primary"
                            href={applyUrl}
                            target="_blank"
                            rel="noopener noreferrer"
                          >
                            Apply here
                          </a>
                        )}
                        {m.actions.includes("rerate") && (
                          <button
                            type="button"
                            className="chip"
                            disabled={rateMutation.isPending}
                            onClick={() => {
                              pushLocalThread("", {
                                role: "assistant",
                                content: "Rating this job with your current rating model…",
                                at: new Date().toISOString(),
                              });
                              rateMutation.mutate();
                            }}
                          >
                            {job?.score != null ? "Re-rate anyway" : "Rate this job"}
                          </button>
                        )}
                        {m.actions.includes("make_pack") && !packReady && (
                          <button
                            type="button"
                            className="chip chip-primary"
                            disabled={packBusy}
                            onClick={() => void runPack(false, false)}
                          >
                            {checkingText ?? "Make my CV and cover letter"}
                          </button>
                        )}
                        {m.actions.includes("download_cv") && (
                          <button
                            type="button"
                            className={`chip chip-primary${preparingClass(downloading)}`}
                            disabled={downloading !== null}
                            onClick={() => void reviewFirst("cv")}
                          >
                            {downloadLabel(downloading, "cv", "Download CV")}
                          </button>
                        )}
                        {m.actions.includes("download_cover") && (
                          <button
                            type="button"
                            className={`chip chip-primary${preparingClass(downloading)}`}
                            disabled={downloading !== null}
                            onClick={() => void reviewFirst("cover")}
                          >
                            {downloadLabel(downloading, "cover", "Download cover")}
                          </button>
                        )}
                        {m.actions.includes("copy_pack") && (
                          <button type="button" className="chip" onClick={() => void copyPack()}>
                            {copiedPack ? "Copied" : "Copy pack"}
                          </button>
                        )}
                        {m.actions.includes("rebuild_pack") && (
                          <button
                            type="button"
                            className="chip"
                            onClick={() => void runPack(false, true)}
                          >
                            Rebuild pack
                          </button>
                        )}
                      </div>
                    )}
                    {((m.refuse && i === messages.length - 1 && showRefuseChips) ||
                      (m.local &&
                        i === messages.length - 1 &&
                        !storedMessages.length &&
                        !m.actions?.length)) && (
                      <div className="job-chat-inline-chips">
                        {HELP_CHIPS.filter((c) =>
                          // Under the greeting only questions about the job; app help is in the menu.
                          advanced || m.refuse
                            ? !c.label.startsWith("Who")
                            : !c.label.includes(APP_NAME) && !c.label.startsWith("Who"),
                        ).map((c) => (
                          <button
                            key={c.label}
                            type="button"
                            className="chip"
                            onClick={() => send(c.text)}
                          >
                            {c.label}
                          </button>
                        ))}
                        {!packReady && (advanced || m.refuse) && (
                          <button
                            type="button"
                            className="chip chip-primary"
                            onClick={() => void runPack(false, false)}
                          >
                            Build CV + cover{packCost ? ` · ${packCost}` : ""}
                          </button>
                        )}
                      </div>
                    )}
                  </div>
                </div>
              );
            })}
            {chatMutation.isPending && (
              <div className="job-chat-row is-bot">
                <div className="job-chat-avatar is-bot" aria-hidden>
                  <Bot size={16} />
                </div>
                <div className="job-chat-bubble is-bot">
                  <div className="job-chat-who">{APP_NAME}</div>
                  <Loader size={14} className="animate-spin" /> Working…
                </div>
              </div>
            )}
          </div>
          <div className="job-chat-composer">
            <div className="job-chat-composer-box">
              <textarea
                value={input}
                onChange={(e) => setInput(e.target.value)}
                placeholder="Ask a follow-up, or paste application form questions…"
                rows={2}
                onKeyDown={(e) => {
                  if (e.key === "Enter" && !e.shiftKey) {
                    e.preventDefault();
                    send();
                  }
                }}
              />
              <button
                type="button"
                className="btn btn-primary"
                disabled={
                  !input.trim() || input.trim().length > LIMITS.chat || chatMutation.isPending
                }
                onClick={() => send()}
              >
                <Send size={14} /> Send
              </button>
            </div>
            <CharCount value={input} max={LIMITS.chat} />
            <p className="job-chat-hint">
              {packReady
                ? "Your CV and cover letter are ready: Download my CV at the top, both files in Tools. Or ask a follow-up."
                : "Ask anything about this job, or paste the questions from the application form."}
            </p>
          </div>
        </section>

        <aside className={`job-chat-inspector${sheetOpen ? " is-open" : ""}`}>
          <div className="job-chat-sheet-handle" aria-hidden />
          <div className="job-chat-drawer-head">
            <strong>{advanced ? `Step: ${activeStepId}` : "Job and fit"}</strong>
            <button
              type="button"
              className="job-chat-drawer-close"
              aria-label="Close panel"
              onClick={() => setSheetOpen(false)}
            >
              <X size={18} />
            </button>
          </div>
          {advanced ? (
            <>
              <div className="job-chat-badge">structured</div>
              <pre>{stepOut}</pre>
            </>
          ) : (
            <>
              {isMobileChat && facts.length > 0 && (
                <p className="jp-facts">
                  {facts.map((fact) => (
                    <span key={fact}>{fact}</span>
                  ))}
                </p>
              )}
              <section className="jp-fit">{fitBlock}</section>
              {job?.work_rights_note && <p className="s2-note">{job.work_rights_note}</p>}
              {job?.not_english && (
                <p className="s2-note">
                  This post is not in English. We write CVs and letters in English only for now.
                </p>
              )}
              {(job?.short_preview || job?.needs_full_text) && <ShortPreview job={job} />}
              {job?.full_text && (
                <section className="jp-job">
                  <h2>The job post</h2>
                  <JobText text={job.full_text} />
                </section>
              )}
            </>
          )}
          <button type="button" className="job-chat-advanced-toggle" onClick={toggleAdvanced}>
            {advanced ? "Hide advanced tools" : "Show advanced tools (models, run steps)"}
          </button>
        </aside>
      </div>

      {limitKind && <LimitContactModal kind={limitKind} onClose={() => setLimitKind(null)} />}
      {pasteJdModal}
      {reviewModal}
    </div>
  );
}
