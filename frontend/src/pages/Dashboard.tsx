import { useState, useEffect, useRef } from "react";
import { useNavigate, useLocation } from "react-router-dom";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import {
  Search,
  AlertTriangle,
  Plus,
  RefreshCw,
  SlidersHorizontal,
  AlertCircle,
  X,
  Loader,
  ChevronLeft,
  ChevronRight,
  Briefcase,
  Clock,
} from "lucide-react";
import toast from "react-hot-toast";
import { JobCard, FitSegments, shortWhy } from "../components/JobCard";
import { timeAgo } from "../utils/time";
import { CREDITS_REFETCH, creditGate, fmtCredits, scoreRestLabel } from "../utils/credits";
import { ManualJDModal } from "../components/ManualJDModal";
import { LimitContactModal, limitKindFor, type LimitKind } from "../components/LimitContactModal";
import { jobsApi, crawlerApi, cvApi, userApi } from "../api/index";
import { useAuthStore } from "../hooks/useStores";
import { getReadyGaps } from "../utils/profileCompleteness";
import { PREFERENCES_KEY } from "../utils/queryKeys";

type ScoreFilterId = "6plus" | "7plus" | "8plus" | "below6" | "unrated" | "all";
type ViewMode = "active" | "all" | "old" | "filtered";

const SCORE_FILTER_OPTS: {
  id: ScoreFilterId;
  label: string;
  hint: string;
  score_min: number;
  score_max: number;
  rating: "all" | "rated" | "unrated";
}[] = [
  {
    id: "6plus",
    label: "6+",
    hint: "Score 6-10",
    score_min: 6,
    score_max: 10,
    rating: "rated",
  },
  {
    id: "7plus",
    label: "7+",
    hint: "Score 7-10, strong matches",
    score_min: 7,
    score_max: 10,
    rating: "rated",
  },
  {
    id: "8plus",
    label: "8+",
    hint: "Score 8-10, top picks",
    score_min: 8,
    score_max: 10,
    rating: "rated",
  },
  {
    id: "below6",
    label: "Below 6",
    hint: "Score 1-5",
    score_min: 1,
    score_max: 5,
    rating: "rated",
  },
  {
    id: "unrated",
    label: "Unrated",
    hint: "Not scored yet",
    score_min: 0,
    score_max: 10,
    rating: "unrated",
  },
  {
    id: "all",
    label: "All scores",
    hint: "Every job in your account",
    score_min: 0,
    score_max: 10,
    rating: "all",
  },
];

const STATUS_OPTS: { label: string; value: string | undefined }[] = [
  { label: "All", value: undefined },
  { label: "New", value: "NEW" },
  { label: "Saved", value: "SAVED" },
  { label: "Half applied", value: "HALF_APPLIED" },
  { label: "Applied", value: "APPLIED" },
  { label: "Follow up", value: "FOLLOWUP" },
  { label: "Interviewing", value: "INTERVIEWING" },
  { label: "Offer", value: "OFFER" },
  { label: "Rejected", value: "REJECTED" },
];

const SOURCE_OPTS: { label: string; value: string | undefined }[] = [
  { label: "All sources", value: undefined },
  { label: "Jooble", value: "jooble" },
  { label: "Indeed", value: "jobsapi-indeed" },
  { label: "JSearch", value: "jsearch" },
  { label: "LinkedIn", value: "jobsapi-linkedin" },
  { label: "Manual", value: "manual" },
];

function timeGreeting(): string {
  const h = new Date().getHours();
  if (h < 12) return "Good morning";
  if (h < 17) return "Good afternoon";
  return "Good evening";
}

function formatLastCrawl(iso?: string | null): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  if (isNaN(d.getTime())) return null;
  const diffH = (Date.now() - d.getTime()) / 36e5;
  if (diffH < 1) return "Last search: just now";
  if (diffH < 24) return `Last search: ${Math.floor(diffH)}h ago`;
  const diffD = Math.floor(diffH / 24);
  return `Last search: ${diffD}d ago`;
}

function JobsSkeleton() {
  return (
    <div className="jobs-grid" aria-label="Loading your jobs" role="group">
      {Array.from({ length: 6 }).map((_, i) => (
        <div key={i} className="dash-skeleton-card" aria-hidden="true">
          <div className="dash-skeleton-line w-30" />
          <div className="dash-skeleton-line w-80" />
          <div className="dash-skeleton-line w-55" />
          <div className="dash-skeleton-line w-100" />
        </div>
      ))}
    </div>
  );
}

function Pagination({
  page,
  totalPages,
  onPage,
}: {
  page: number;
  totalPages: number;
  onPage: (p: number) => void;
}) {
  const pages: (number | "…")[] = [];

  if (totalPages <= 7) {
    for (let i = 1; i <= totalPages; i++) pages.push(i);
  } else {
    pages.push(1);
    if (page > 3) pages.push("…");
    for (let i = Math.max(2, page - 1); i <= Math.min(totalPages - 1, page + 1); i++) pages.push(i);
    if (page < totalPages - 2) pages.push("…");
    pages.push(totalPages);
  }

  return (
    <div
      style={{
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        gap: "var(--space-1)",
        marginTop: "var(--space-7)",
        flexWrap: "wrap",
      }}
    >
      <button
        onClick={() => onPage(page - 1)}
        disabled={page === 1}
        className="btn btn-ghost"
        style={{
          padding: "var(--space-2) var(--space-4)",
          fontSize: "var(--text-sm)",
          gap: "var(--space-1)",
        }}
      >
        <ChevronLeft size={14} /> Prev
      </button>

      {pages.map((p, i) =>
        p === "…" ? (
          <span
            key={`e${i}`}
            style={{
              padding: "var(--space-2)",
              color: "var(--text-muted)",
              fontSize: "var(--text-sm)",
            }}
          >
            …
          </span>
        ) : (
          <button
            key={p}
            onClick={() => onPage(p as number)}
            className={p === page ? "btn btn-primary" : "btn btn-ghost"}
            style={{
              padding: "var(--space-2) 0",
              minWidth: 36,
              fontSize: "var(--text-sm)",
              justifyContent: "center",
            }}
          >
            {p}
          </button>
        ),
      )}

      <button
        onClick={() => onPage(page + 1)}
        disabled={page === totalPages}
        className="btn btn-ghost"
        style={{
          padding: "var(--space-2) var(--space-4)",
          fontSize: "var(--text-sm)",
          gap: "var(--space-1)",
        }}
      >
        Next <ChevronRight size={14} />
      </button>
    </div>
  );
}

function FilterChip({
  label,
  active,
  onClick,
}: {
  label: string;
  active: boolean;
  onClick: () => void;
}) {
  return (
    <button
      onClick={onClick}
      style={{
        padding: "var(--space-2) var(--space-3)",
        fontSize: "var(--text-xs)",
        borderRadius: "var(--radius-pill)",
        cursor: "pointer",
        border: active ? "none" : "1px solid var(--border)",
        background: active ? "var(--accent)" : "var(--bg-secondary)",
        color: active ? "#fff" : "var(--text-secondary)",
        fontWeight: active ? 600 : 400,
        transition: "all 0.15s",
        whiteSpace: "nowrap",
      }}
    >
      {label}
    </button>
  );
}

export function Dashboard() {
  const { user } = useAuthStore();
  const [localCrawling, setLocalCrawling] = useState(false);
  const [scoreFilter, setScoreFilter] = useState<ScoreFilterId>("all");
  const [viewMode, setViewMode] = useState<ViewMode>("active");
  const [statusFilter, setStatusFilter] = useState<string | undefined>(undefined);
  const [sourceFilter, setSourceFilter] = useState<string | undefined>(undefined);
  const [page, setPage] = useState(1);
  const [showManual, setShowManual] = useState(false);
  const [showFilters, setShowFilters] = useState(false);
  const [sortBy, setSortBy] = useState<"score" | "newest">("score");
  const [showWeak, setShowWeak] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const navigate = useNavigate();
  const location = useLocation();
  const [debouncedQuery, setDebouncedQuery] = useState("");
  const [jobIdFilter, setJobIdFilter] = useState<string | undefined>(undefined);
  const [limitModalKind, setLimitModalKind] = useState<LimitKind | null>(null);

  const openLimitModal = (kind: LimitKind) => setLimitModalKind(kind);

  useEffect(() => {
    const t = setTimeout(() => setDebouncedQuery(searchQuery), 300);
    return () => clearTimeout(t);
  }, [searchQuery]);

  // Deep link from elsewhere (e.g. the "CVs you've built" dropdown), jump
  // straight to that exact job by id instead of opening a detail modal out
  // of context, so it renders through the normal card + filter flow. Keyed
  // on location.search (not []) so it fires even when already on this page.
  useEffect(() => {
    const id = new URLSearchParams(location.search).get("job_id");
    if (!id) return;
    setJobIdFilter(id);
    setPage(1);
    navigate("/", { replace: true });
  }, [location.search, navigate]);

  const queryClient = useQueryClient();

  const rateMutation = useMutation({
    mutationFn: () => jobsApi.rateAll(),
    onSuccess: (res: any) => {
      queryClient.invalidateQueries({ queryKey: ["crawl-status"] });

      const queued = res?.queued ?? 0;
      const willRate = res?.will_rate_up_to ?? queued;
      const ratingsRemaining = res?.ratings_remaining ?? 0;

      if (queued === 0 || res?.message?.includes("No unrated")) {
        toast("Every job is already scored.", { duration: 3000 });
        return;
      }

      if (willRate <= 0 || ratingsRemaining <= 0) {
        toast.error(
          "Rating limit reached. Unrated jobs stay in your list until your quota resets.",
          { duration: 6000 },
        );
        openLimitModal("rating");
        return;
      }

      toast(`Rating up to ${willRate} job${willRate === 1 ? "" : "s"}...`, {
        duration: 4000,
      });
      queryClient.invalidateQueries({ queryKey: ["jobs"] });
      [2000, 4000, 7000, 10000, 15000, 20000, 30000].forEach((delay) => {
        setTimeout(() => {
          queryClient.invalidateQueries({ queryKey: ["jobs"] });
          queryClient.invalidateQueries({ queryKey: ["crawl-status"] });
        }, delay);
      });
    },
    onError: (err: any) => {
      const detail = err.response?.data?.detail || "Rating failed";
      const kind = limitKindFor(err.response?.status, detail);
      if (kind) openLimitModal(kind);
      toast.error(detail, { duration: kind ? 6000 : undefined });
    },
  });

  const userId = user?.id ?? user?._id ?? "anonymous";
  const activeScoreFilter =
    SCORE_FILTER_OPTS.find((o) => o.id === scoreFilter) ?? SCORE_FILTER_OPTS[0];

  // exclude_terminal = active view + no specific status selected
  const excludeTerminal = viewMode === "active" && !statusFilter;
  // Active hides Old jobs, Everything shows them too. Old jobs and Hidden by filters
  // show only their own.
  const ageParam = viewMode;

  const hasActiveFilters =
    scoreFilter !== "all" ||
    !!statusFilter ||
    !!sourceFilter ||
    !!debouncedQuery ||
    viewMode !== "active";

  const activeFilterCount = [
    scoreFilter !== "all",
    !!statusFilter,
    !!sourceFilter,
    !!debouncedQuery,
  ].filter(Boolean).length;

  // isPending, not isLoading: the query waits for the account, and "not asked yet" is not
  // "you have no jobs".
  const { data, isPending, isError, refetch } = useQuery({
    queryKey: [
      "jobs",
      userId,
      scoreFilter,
      statusFilter,
      sourceFilter,
      page,
      debouncedQuery,
      viewMode,
      jobIdFilter,
      sortBy,
    ],
    enabled: !!user,
    queryFn: () =>
      jobsApi.list({
        score_min: activeScoreFilter.score_min,
        score_max: activeScoreFilter.score_max,
        rating: activeScoreFilter.rating,
        status: statusFilter,
        source: sourceFilter,
        page,
        limit: 20,
        q: debouncedQuery || undefined,
        exclude_terminal: excludeTerminal,
        job_id: jobIdFilter,
        sort: sortBy,
        age: ageParam,
      }),
    // Coming back from a job page must not show its old "Scoring..." card.
    refetchOnMount: "always",
    refetchInterval: (q) => (q.state.data?.jobs.some((j) => j.rating_in_progress) ? 4000 : 30000),
  });
  // Typed but not answered yet: the search runs on the server, over all jobs.
  const searching = searchQuery !== debouncedQuery || (!!debouncedQuery && isPending);

  const crawlMutation = useMutation({
    mutationFn: async () => {
      if (isCrawling) throw new Error("already_crawling");
      setLocalCrawling(true);
      return crawlerApi.search();
    },
    onSuccess: async (res) => {
      const count = (n: number, noun: string) =>
        `${n.toLocaleString("en-US")} ${noun}${n === 1 ? "" : "s"}`;
      if (res.warning) {
        // A source failed: say so, never a bare "Found 0 jobs".
        const got = res.stored > 0 ? `${count(res.stored, "new job")} added. ` : "";
        toast(`${got}${res.warning}`, { duration: 7000 });
      } else {
        const checked = count(res.found, "opening");
        toast.success(
          (res.stored > 0
            ? `Added ${count(res.stored, "new job")} (checked ${checked})`
            : `Checked ${checked}, no new matches`) +
            (res.new_old > 0 ? ` (${res.new_old} already old, see Old jobs)` : "") +
            (res.new_hidden > 0
              ? ` (${res.new_hidden} above your level, see Hidden by filters)`
              : ""),
        );
      }
      queryClient.invalidateQueries({ queryKey: ["jobs"] });
      queryClient.invalidateQueries({ queryKey: ["kanban"] });
      queryClient.invalidateQueries({ queryKey: ["crawl-status"] });

      if (res.stored <= 0 || prefs?.auto_score === false) return;

      try {
        const status = await crawlerApi.status();
        const isFullAccess = !!(
          user?.isAdmin ||
          status.is_admin ||
          status.token_quota_unlimited ||
          status.full_access ||
          (status.full_access_until && new Date(status.full_access_until) > new Date())
        );
        const ratingsLeft = isFullAccess
          ? 999
          : Math.max(0, (status.rating_limit ?? 0) - (status.ratings_used ?? 0));
        const tokensBlocked =
          !status.token_quota_unlimited &&
          (status.daily_token_limit ?? 0) > 0 &&
          (status.daily_tokens_remaining ?? 1) <= 0;

        if (!isFullAccess && (ratingsLeft <= 0 || tokensBlocked)) {
          toast.error(
            tokensBlocked
              ? "AI token limit reached. New jobs saved but not rated. Resets at midnight local time or contact admin."
              : "Rating limit reached. New jobs saved but not rated. Contact admin or wait for reset.",
            { duration: 6000 },
          );
          openLimitModal(tokensBlocked ? "token_daily" : "rating");
          return;
        }

        const r = await jobsApi.rateAll({ auto: true });
        const willRate = r?.will_rate_up_to ?? r?.queued ?? 0;
        if (willRate > 0) {
          toast(`Rating up to ${willRate} new job${willRate === 1 ? "" : "s"}...`, {
            duration: 3000,
          });
          [2000, 4000, 7000, 10000, 15000, 20000, 30000].forEach((delay) => {
            setTimeout(() => {
              queryClient.invalidateQueries({ queryKey: ["jobs"] });
              queryClient.invalidateQueries({ queryKey: ["crawl-status"] });
            }, delay);
          });
        }
      } catch (err: any) {
        const detail = err.response?.data?.detail || "Could not rate new jobs";
        const kind = limitKindFor(err.response?.status, detail);
        if (kind) {
          toast.error(`${detail} New jobs were saved but not rated.`, {
            duration: 6000,
          });
          openLimitModal(kind);
        } else {
          toast.error(detail);
        }
      }
    },
    // Runs after every outcome, including the early returns above.
    onSettled: () => setLocalCrawling(false),
    onError: (err: any) => {
      if (err.message === "already_crawling") return;
      const detail = err.response?.data?.detail || "Search failed";
      const kind = limitKindFor(err.response?.status, detail);
      if (kind) openLimitModal(kind);
      toast.error(detail, { duration: kind ? 6000 : undefined });
    },
  });

  const statusQ = useQuery({
    queryKey: ["crawl-status"],
    queryFn: crawlerApi.status,
    // Poll fast while a search runs on the server, so a refreshed page keeps
    // showing "Searching..." and picks the new jobs up when it finishes.
    refetchInterval: (q) => (q.state.data?.crawl_in_progress ? 4000 : 45000),
    ...CREDITS_REFETCH,
  });
  const crawlingOnServer = !!statusQ.data?.crawl_in_progress;
  const isCrawling = localCrawling || crawlingOnServer;
  const wasCrawlingOnServer = useRef(false);
  useEffect(() => {
    if (wasCrawlingOnServer.current && !crawlingOnServer) {
      queryClient.invalidateQueries({ queryKey: ["jobs"] });
    }
    wasCrawlingOnServer.current = crawlingOnServer;
  }, [crawlingOnServer, queryClient]);

  // 404 (no CV uploaded yet) is a valid, expected state here, don't retry it.
  const cvQ = useQuery({ queryKey: ["cv"], queryFn: cvApi.get, retry: false });
  const prefsQ = useQuery({ queryKey: PREFERENCES_KEY, queryFn: userApi.getPreferences });
  const prefs = prefsQ.data;

  const missingProfileFields = getReadyGaps(cvQ.data, prefs);
  // Preferences + CV queries haven't resolved yet, don't block the button on a false "missing" read.
  const profileCheckReady = prefsQ.isSuccess && (cvQ.isSuccess || cvQ.isError);
  const hasRequiredProfile = !profileCheckReady || missingProfileFields.length === 0;

  const requireCompleteProfile = () => {
    if (hasRequiredProfile) return true;
    toast.error(
      `Finish setup before searching: ${missingProfileFields.map((f) => f.label.toLowerCase()).join(", ")}.`,
      { duration: 6000 },
    );
    navigate("/welcome");
    return false;
  };

  const usage = statusQ.data;
  const isFull = !!(
    user?.isAdmin ||
    usage?.is_admin ||
    usage?.token_quota_unlimited ||
    usage?.full_access ||
    (usage?.full_access_until && new Date(usage.full_access_until) > new Date())
  );
  const ratingsUsed = usage?.ratings_used ?? 0;
  const ratingsLimit = usage?.rating_limit ?? 10;
  const ratingsRemaining = isFull ? 999 : Math.max(0, ratingsLimit - ratingsUsed);
  const isRatingsLimited = !isFull && ratingsUsed >= ratingsLimit;

  const gate = creditGate(usage, isFull);
  const dailyTokenLimit = usage?.daily_token_limit ?? 0;
  const tokensUnlimited = gate.unlimited;
  const dailyTokensRemaining = gate.dailyLeft;
  const hasTopup = gate.hasTopup;
  const isDailyTokensLimited = gate.dailyOut;
  const isMonthlyTokensLimited = gate.monthlyOut;
  const isTokensLimited = gate.blocked;
  const tokenLimitKind: LimitKind = isMonthlyTokensLimited ? "token_monthly" : "token_daily";

  const searchesUsed = usage?.searches_used ?? 0;
  const searchesLimit = usage?.search_limit ?? 5;
  const searchesRemaining = isFull ? 999 : Math.max(0, searchesLimit - searchesUsed);

  const canRate = user?.isAdmin || (ratingsRemaining > 0 && !isTokensLimited);
  const canSearch = user?.isAdmin || (searchesRemaining > 0 && !isTokensLimited);

  const jobs = data?.jobs ?? [];
  const totalPages = data?.pages ?? 1;

  // "Do this next": the best strong match not yet applied to.
  const nextQ = useQuery({
    queryKey: ["jobs", userId, "next-step"],
    enabled: !!user,
    queryFn: () =>
      jobsApi.list({
        score_min: 7,
        score_max: 10,
        rating: "rated",
        exclude_terminal: true,
        limit: 1,
        sort: "score",
      }),
  });
  const nextJob = nextQ.data?.jobs?.[0];
  const hasCv = cvQ.isSuccess && !!cvQ.data;
  const followUps: number = usage?.stale_followup_count ?? 0;

  const unratedCount = usage?.unrated_count ?? 0;
  // What the scoring run after the last search did; null when there was none.
  const scoring = (usage as any)?.last_search_scoring;
  const scoringNote =
    prefs?.auto_score === false
      ? "Auto-scoring is off."
      : scoring?.scored > 0
        ? `We scored ${scoring.scored} job${scoring.scored === 1 ? "" : "s"} from your last search.`
        : scoring?.failed
          ? "Scoring did not work after your last search."
          : "These jobs have not been scored yet.";
  const restCredits: number | null = (usage as any)?.score_rest_credits ?? null;
  const restLabel = scoreRestLabel(unratedCount, restCredits);
  const activeAccountCount = usage?.active_count ?? data?.account_total ?? 0;
  const lastCrawlLabel = formatLastCrawl(usage?.last_crawl_at);
  const firstName = user?.name?.trim().split(/\s+/)[0] || "there";

  const handleStatusFilter = (val: string | undefined) => {
    setStatusFilter(val);
    // when picking a specific terminal status, switch to "all" view so it shows
    if (val === "APPLIED" || val === "REJECTED" || val === "OFFER") {
      setViewMode("all");
    }
    setPage(1);
  };

  const clearAllFilters = () => {
    setScoreFilter("all");
    setStatusFilter(undefined);
    setSourceFilter(undefined);
    setSearchQuery("");
    setViewMode("active");
    setPage(1);
  };

  const packsUsed = usage?.apply_packs_used ?? 0;
  const packsLimit = usage?.apply_pack_limit ?? 0;
  const packsRemaining = isFull
    ? 999
    : Math.max(0, (usage?.apply_packs_remaining ?? packsLimit - packsUsed) || 0);
  const packsUnlimited = isFull || packsLimit >= 9999;
  const dailyTokensLeft = dailyTokensRemaining ?? 0;
  const searchesNearLimit = !isFull && searchesRemaining <= 1;
  const ratingsNearLimit = !isFull && (isRatingsLimited || ratingsRemaining <= 2);
  const tokensNearLimit = gate.nearLimit;
  const packsNearLimit = !packsUnlimited && packsRemaining <= 0;
  const showLimitWarning =
    !!usage &&
    !user?.isAdmin &&
    !isFull &&
    (searchesNearLimit || ratingsNearLimit || tokensNearLimit || packsNearLimit);

  const nextWhere = nextJob
    ? [
        nextJob.company,
        nextJob.location,
        nextJob.salary_text,
        (nextJob.posted_at_actual || nextJob.crawled_at) &&
          `${nextJob.posted_at_actual ? "posted" : "found"} ${timeAgo(nextJob.posted_at_actual || nextJob.crawled_at)}`,
      ]
        .filter(Boolean)
        .join(", ")
    : "";
  const nextMet = nextJob?.matched_strengths?.length ?? 0;
  const nextTotal = nextMet + (nextJob?.gaps?.length ?? 0);
  const goodJobs = jobs.filter((j) => j.score == null || j.score >= 5);
  const weakJobs = jobs.filter((j) => j.score != null && j.score < 5);
  const invalidateJobs = () => {
    queryClient.invalidateQueries({ queryKey: ["jobs"] });
    queryClient.invalidateQueries({ queryKey: ["kanban"] });
    queryClient.invalidateQueries({ queryKey: ["crawl-status"] }); // holds the unscored count
  };

  return (
    <div className="page-shell dash-page dn-page">
      <section className="dn-next" aria-labelledby="dn-next-h">
        <p className="dn-greet">
          {timeGreeting()}, {firstName}. Here is what to do next.
        </p>
        <div className="dn-card">
          <div className="dn-card-main">
            {profileCheckReady && !hasCv ? (
              <>
                <h1 id="dn-next-h" className="dn-title">
                  Upload your CV
                </h1>
                <p className="dn-lead">
                  We read every job against it, so you see the good ones first and why they fit.
                </p>
                <div className="dn-actions">
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => navigate("/settings?section=profile")}
                  >
                    Upload your CV
                  </button>
                </div>
              </>
            ) : nextJob ? (
              <>
                <h1 id="dn-next-h" className="dn-title">
                  Apply to {nextJob.title}
                  {nextJob.company ? ` at ${nextJob.company}` : ""}
                </h1>
                {nextWhere && <p className="dn-muted">{nextWhere}</p>}
                {shortWhy(nextJob.verdict) && (
                  <p className="dn-lead">{shortWhy(nextJob.verdict)}</p>
                )}
                <div className="dn-actions">
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={() => navigate(`/jobs/${nextJob.id}`)}
                  >
                    {nextJob.apply_pack_ready ? "Download my CV" : "Make my CV and cover letter"}
                  </button>
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={() => navigate(`/jobs/${nextJob.id}`)}
                  >
                    Read the job
                  </button>
                </div>
              </>
            ) : statusQ.isPending || nextQ.isPending ? (
              <h1 id="dn-next-h" className="dn-title">
                Loading...
              </h1>
            ) : unratedCount > 0 ? (
              <>
                <h1 id="dn-next-h" className="dn-title">
                  Score your {unratedCount} new job{unratedCount === 1 ? "" : "s"}
                </h1>
                <p className="dn-lead">
                  {scoringNote} Score the ones waiting here when you want to, so you only spend
                  credits on jobs you care about.
                </p>
                <div className="dn-actions">
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={rateMutation.isPending}
                    onClick={() =>
                      canRate
                        ? rateMutation.mutate()
                        : openLimitModal(isTokensLimited ? tokenLimitKind : "rating")
                    }
                  >
                    {rateMutation.isPending ? "Scoring..." : restLabel}
                  </button>
                </div>
              </>
            ) : (
              <>
                <h1 id="dn-next-h" className="dn-title">
                  Look for new jobs
                </h1>
                <p className="dn-lead">No strong matches are waiting right now.</p>
                <div className="dn-actions">
                  <button
                    type="button"
                    className="btn btn-primary"
                    disabled={isCrawling}
                    onClick={() => {
                      if (!requireCompleteProfile()) return;
                      if (!canSearch) {
                        openLimitModal(isTokensLimited ? tokenLimitKind : "search");
                        return;
                      }
                      crawlMutation.mutate();
                    }}
                  >
                    {isCrawling ? "Searching..." : "Look for new jobs"}
                  </button>
                </div>
              </>
            )}
          </div>
          {nextJob && nextJob.score != null && (
            <div
              className="dn-meter"
              role="img"
              aria-label={`Fit ${nextJob.score} out of 10${nextTotal ? `. Matches ${nextMet} of ${nextTotal} things the job asks for.` : ""}`}
            >
              <div className="dn-meter-num">
                <span>{nextJob.score}</span> out of 10
              </div>
              <FitSegments job={nextJob} size="lg" />
              {nextTotal > 0 && (
                <p className="dn-muted">
                  You match {nextMet} of the {nextTotal} things this job asks for.
                </p>
              )}
            </div>
          )}
        </div>
      </section>

      {statusQ.data?.last_crawl_message && !isCrawling && (
        <p className="dn-source-note" role="status">
          <AlertTriangle size={16} aria-hidden="true" />
          {statusQ.data.last_crawl_partial ? "" : "Your last search had a problem. "}
          {statusQ.data.last_crawl_message}
        </p>
      )}

      {followUps > 0 && (
        <section className="dn-today" aria-labelledby="dn-today-h">
          <h2 id="dn-today-h" className="dn-h2">
            Today
          </h2>
          <div className="dn-today-row">
            <Clock size={20} aria-hidden="true" className="dn-today-icon" />
            <p>
              {followUps} application{followUps === 1 ? " has" : "s have"} had no reply for{" "}
              {usage?.stale_followup_days ?? 7} days or more. A short follow-up often gets one.
            </p>
            <button type="button" className="dn-btn" onClick={() => navigate("/kanban")}>
              Write a follow-up
            </button>
          </div>
        </section>
      )}

      {showLimitWarning && (
        <div
          className={`dash-limit-warning${isRatingsLimited || isTokensLimited || packsRemaining <= 0 ? " is-limit" : ""}`}
          role="status"
        >
          <AlertCircle size={14} />
          <div className="dash-limit-warning-copy">
            <strong>Running low</strong>
            <span>
              {[
                searchesNearLimit
                  ? `${searchesRemaining} search${searchesRemaining === 1 ? "" : "es"} left`
                  : null,
                ratingsNearLimit
                  ? `${ratingsRemaining} rating${ratingsRemaining === 1 ? "" : "s"} left`
                  : null,
                tokensNearLimit
                  ? isTokensLimited
                    ? "AI credits used up"
                    : `${fmtCredits(dailyTokensLeft)} left`
                  : null,
                packsNearLimit ? "Not enough credits for a tailored CV" : null,
              ]
                .filter(Boolean)
                .join(" · ")}
            </span>
          </div>
          <button
            type="button"
            className="btn btn-ghost"
            onClick={() =>
              openLimitModal(
                isTokensLimited || tokensNearLimit
                  ? tokenLimitKind
                  : isRatingsLimited || ratingsNearLimit
                    ? "rating"
                    : packsNearLimit
                      ? "apply_pack"
                      : "search",
              )
            }
          >
            Request more
          </button>
        </div>
      )}

      <div className="dn-list-head">
        <div className="dn-list-title">
          <h2 className="dn-h2">Your matches</h2>
          <p className="dn-muted">
            {data ? (
              <>
                {data.total} job{data.total === 1 ? "" : "s"}
                {!hasActiveFilters
                  ? " in your list"
                  : data.total === 1
                    ? " matches your filters"
                    : " match your filters"}
                {lastCrawlLabel ? `. ${lastCrawlLabel}.` : "."}
              </>
            ) : (
              isPending && "Loading your jobs..."
            )}
          </p>
        </div>
        <label className="dn-sort">
          Sort by
          <select
            value={sortBy}
            onChange={(e) => {
              setSortBy(e.target.value as "score" | "newest");
              setPage(1);
            }}
          >
            <option value="score">Best match</option>
            <option value="newest">Newest</option>
          </select>
        </label>
        <button
          type="button"
          className="dn-btn"
          disabled={isCrawling}
          onClick={() => {
            if (!requireCompleteProfile()) return;
            if (!canSearch) {
              openLimitModal(isTokensLimited ? tokenLimitKind : "search");
              return;
            }
            crawlMutation.mutate();
          }}
        >
          {isCrawling ? "Searching..." : "Look for new jobs"}
        </button>
      </div>

      <div className="dn-tools">
        <input
          type="search"
          placeholder="Search your jobs"
          aria-label="Search your jobs by title, company, place or word"
          value={searchQuery}
          onChange={(e) => {
            setSearchQuery(e.target.value);
            setJobIdFilter(undefined);
            setPage(1);
          }}
          className="input dn-search"
        />
        {searching && (
          <span className="dn-muted" role="status">
            Searching your jobs...
          </span>
        )}
        <button type="button" onClick={() => setShowManual(true)} className="dn-link">
          <Plus size={14} /> Add a job by hand
        </button>
        {unratedCount > 0 && (
          <button
            type="button"
            className="dn-link"
            disabled={rateMutation.isPending}
            onClick={() =>
              canRate
                ? rateMutation.mutate()
                : openLimitModal(isTokensLimited ? tokenLimitKind : "rating")
            }
          >
            {rateMutation.isPending ? "Scoring..." : restLabel}
          </button>
        )}
        <button
          type="button"
          onClick={() => setShowFilters(!showFilters)}
          className="dn-link"
          aria-expanded={showFilters}
        >
          <SlidersHorizontal size={14} /> Filters
          {activeFilterCount > 0 ? ` (${activeFilterCount})` : ""}
        </button>
      </div>

      {showFilters && (
        <div className="card dn-fpanel">
          <div className="dn-frow">
            <span className="dn-flabel">Score</span>
            <div className="dn-fchips">
              {SCORE_FILTER_OPTS.map((o) => (
                <FilterChip
                  key={o.id}
                  label={o.label}
                  active={scoreFilter === o.id}
                  onClick={() => {
                    setScoreFilter(o.id);
                    setJobIdFilter(undefined);
                    setPage(1);
                  }}
                />
              ))}
            </div>
          </div>
          <div className="dn-frow">
            <span className="dn-flabel">Status</span>
            <div className="dn-fchips">
              {STATUS_OPTS.map((o) => (
                <FilterChip
                  key={o.label}
                  label={o.label}
                  active={statusFilter === o.value}
                  onClick={() => handleStatusFilter(o.value)}
                />
              ))}
            </div>
          </div>
          <div className="dn-frow">
            <span className="dn-flabel">Source</span>
            <div className="dn-fchips">
              {SOURCE_OPTS.filter((o) => o.value !== "jooble" || statusQ.data?.jooble_enabled).map(
                (o) => (
                  <FilterChip
                    key={o.label}
                    label={o.label}
                    active={sourceFilter === o.value}
                    onClick={() => {
                      setSourceFilter(o.value);
                      setPage(1);
                    }}
                  />
                ),
              )}
            </div>
          </div>
          <div className="dn-frow">
            <span className="dn-flabel">Show</span>
            <div className="dn-fseg" role="group" aria-label="Which jobs to show">
              <button
                type="button"
                className={viewMode === "active" ? "on" : ""}
                onClick={() => {
                  setViewMode("active");
                  setStatusFilter(undefined);
                  setJobIdFilter(undefined);
                  setPage(1);
                }}
              >
                Active
              </button>
              <button
                type="button"
                className={viewMode === "all" ? "on" : ""}
                onClick={() => {
                  setViewMode("all");
                  setJobIdFilter(undefined);
                  setPage(1);
                }}
              >
                Everything
              </button>
              <button
                type="button"
                className={viewMode === "old" ? "on" : ""}
                onClick={() => {
                  setViewMode("old");
                  setStatusFilter(undefined);
                  setJobIdFilter(undefined);
                  setPage(1);
                  void jobsApi.markOldSeen().then(() => {
                    queryClient.invalidateQueries({ queryKey: ["jobs"] });
                  });
                }}
              >
                Old jobs
                {(data?.old_new ?? 0) > 0 && viewMode !== "old" ? (
                  <span
                    style={{
                      marginLeft: "var(--space-1)",
                      fontSize: "var(--text-xs)",
                      fontWeight: 600,
                      color: "var(--accent, var(--text))",
                    }}
                  >
                    {data?.old_new} new
                  </span>
                ) : null}
              </button>
              <button
                type="button"
                className={viewMode === "filtered" ? "on" : ""}
                onClick={() => {
                  setViewMode("filtered");
                  setStatusFilter(undefined);
                  setJobIdFilter(undefined);
                  setPage(1);
                }}
              >
                Hidden by filters ({data?.filtered_total ?? 0})
              </button>
            </div>
            {hasActiveFilters && (
              <button type="button" onClick={clearAllFilters} className="dn-fclear">
                Clear all filters
              </button>
            )}
          </div>
        </div>
      )}

      {isPending ? (
        <JobsSkeleton />
      ) : isError && !data ? (
        <div className="dash-empty" role="alert">
          <h2 className="dash-empty-title">Could not load your jobs</h2>
          <button type="button" className="btn btn-primary" onClick={() => void refetch()}>
            Try again
          </button>
        </div>
      ) : jobs.length === 0 ? (
        <div className="dash-empty">
          <div className="dash-empty-icon">
            {hasActiveFilters ? <SlidersHorizontal size={28} /> : <Briefcase size={28} />}
          </div>
          <h2 className="dash-empty-title">
            {viewMode === "filtered"
              ? "Nothing is hidden by your level"
              : hasActiveFilters
                ? activeAccountCount > 0
                  ? `${activeAccountCount} job${activeAccountCount === 1 ? " is" : "s are"} hidden by your filters`
                  : "No jobs match these filters"
                : "No jobs yet"}
          </h2>
          <p className="dash-empty-text">
            {hasActiveFilters
              ? viewMode === "active"
                ? "Try switching to Everything to include applied, rejected and old roles, or clear filters."
                : "Broaden the score range or clear filters to see more roles."
              : "Search once and we will find jobs on Indeed, Google for Jobs and your company boards that match your CV, then score each one."}
          </p>
          {!hasActiveFilters ? (
            <button
              onClick={() => {
                if (!requireCompleteProfile()) return;
                if (!canSearch) {
                  openLimitModal(isTokensLimited ? tokenLimitKind : "search");
                  return;
                }
                if (!isCrawling) crawlMutation.mutate();
              }}
              disabled={isCrawling}
              className="btn btn-primary"
            >
              <Search size={14} /> {isCrawling ? "Searching..." : "Search for jobs"}
            </button>
          ) : (
            <div
              style={{
                display: "flex",
                gap: "var(--space-2)",
                justifyContent: "center",
                flexWrap: "wrap",
              }}
            >
              {viewMode === "active" && (
                <button
                  onClick={() => {
                    setViewMode("all");
                    setPage(1);
                  }}
                  className="btn btn-secondary"
                >
                  Show all (including Applied/Rejected)
                </button>
              )}
              <button onClick={clearAllFilters} className="btn btn-ghost">
                Clear filters
              </button>
            </div>
          )}
        </div>
      ) : (
        <>
          {goodJobs.length > 0 && (
            <ol className="dn-list">
              {goodJobs.map((job) => (
                <JobCard
                  key={job.id}
                  job={job}
                  variant="row"
                  filtered={viewMode === "filtered"}
                  onStatusChange={invalidateJobs}
                  onHidden={invalidateJobs}
                />
              ))}
            </ol>
          )}
          {weakJobs.length > 0 && (
            <>
              <button
                type="button"
                className="dn-weak-toggle"
                aria-expanded={showWeak || goodJobs.length === 0}
                onClick={() => setShowWeak(!showWeak)}
              >
                {showWeak || goodJobs.length === 0
                  ? "Hide weaker matches"
                  : `Show ${weakJobs.length} weaker match${weakJobs.length === 1 ? "" : "es"}`}
              </button>
              {(showWeak || goodJobs.length === 0) && (
                <ol className="dn-list is-weak">
                  {weakJobs.map((job) => (
                    <JobCard
                      key={job.id}
                      job={job}
                      variant="row"
                      filtered={viewMode === "filtered"}
                      onStatusChange={invalidateJobs}
                      onHidden={invalidateJobs}
                    />
                  ))}
                </ol>
              )}
            </>
          )}
        </>
      )}

      {totalPages > 1 && <Pagination page={page} totalPages={totalPages} onPage={setPage} />}

      {usage && !tokensUnlimited && dailyTokenLimit > 0 && (
        <p className="dn-credits">
          AI credits today: {fmtCredits(dailyTokensRemaining ?? 0)} left of{" "}
          {fmtCredits(dailyTokenLimit)}
          {hasTopup
            ? `, plus ${((usage as any).topup_credits_remaining + ((usage as any).promo_credits_remaining ?? 0)).toLocaleString()} extra credits`
            : ""}
          . Scoring, chat and tailored CVs all use them. They reset at midnight.
        </p>
      )}

      {showManual && (
        <ManualJDModal
          canRate={canRate}
          ratingsRemaining={ratingsRemaining}
          onLimitReached={openLimitModal}
          onClose={() => setShowManual(false)}
          onAdded={() => {
            queryClient.invalidateQueries({ queryKey: ["jobs"] });
            queryClient.invalidateQueries({ queryKey: ["crawl-status"] });
          }}
        />
      )}

      {limitModalKind && (
        <LimitContactModal kind={limitModalKind} onClose={() => setLimitModalKind(null)} />
      )}
    </div>
  );
}
