import { useEffect, useRef, useState } from "react";
import {
  Trash2,
  ChevronDown,
  ChevronUp,
  Database,
  Clock,
  Star,
  TrendingDown,
  Layers,
  Ban,
  AlertTriangle,
  RefreshCw,
  Plus,
} from "lucide-react";
import { ProgressBar } from "../components/ProgressBar";
import { AdminModels } from "../components/AdminModels";
import { SetRatingModelModal } from "../components/SetRatingModelModal";
import { Drawer } from "../admin/Drawer";
import type { Plan } from "../admin/PlansPage";
import { errText, providerName } from "../admin/names";
import { useAuthStore } from "../hooks/useStores";
import { adminApi, jobsApi } from "../api";
import { getErrorDetail } from "../api/client";
import { toast } from "react-hot-toast";
import type { AiModelCatalogEntry, AiProviderStatus, ModelPurpose } from "../types";

interface AiUsageSnapshot {
  total_tokens?: number;
  llm_calls?: number;
  embedding_calls?: number;
  estimated_cost_usd?: number;
}

interface AiUsage {
  cost_estimation_enabled?: boolean;
  lifetime?: AiUsageSnapshot;
  today?: AiUsageSnapshot;
  this_month?: AiUsageSnapshot & { month?: string };
}

interface PlatformAiSummary {
  providers?: {
    main_llm?: string;
    rating_llm?: string;
    rating_model?: string;
  };
  cost_estimation_enabled?: boolean;
  monthly_budget_usd?: number | null;
  monthly_spent_usd?: number;
  monthly_remaining_usd?: number | null;
  today?: AiUsageSnapshot;
  this_month?: AiUsageSnapshot & { month?: string };
  lifetime?: AiUsageSnapshot;
  note?: string;
}

const DEFAULT_DAILY_TOKEN_LIMIT = 250_000;

interface AdminUser {
  id: string;
  email: string;
  name: string;
  searches_used: number;
  ratings_used: number;
  search_limit: number;
  rating_limit: number;
  daily_tokens_used?: number;
  monthly_tokens_used?: number;
  daily_token_limit?: number;
  monthly_token_limit?: number;
  topup_credits_remaining?: number;
  topup_expires_at?: string | null;
  daily_tokens_remaining?: number | null;
  monthly_tokens_remaining?: number | null;
  unlimited?: boolean;
  full_access?: boolean;
  full_access_until?: string;
  admin_notes?: string;
  ai_usage?: AiUsage;
  last_login_at?: string;
  last_active_at?: string;
  last_search_at?: string;
  last_manual_rate_at?: string;
  suspended?: boolean;
  plan_id?: string | null;
  plan_name?: string | null;
  plan_until?: string | null;
  promo_credits_remaining?: number;
  free_packs?: number;
  suspended_reason?: string;
  suspended_at?: string;
  created_at?: string;
  rating_provider?: string;
  rating_model?: string;
  rating_model_request?: { model: string; note: string; requested_at: string } | null;
  apply_pack_provider?: string;
  apply_pack_model?: string;
  apply_pack_model_request?: { model: string; note: string; requested_at: string } | null;
  cv_parsing_provider?: string;
  cv_parsing_model?: string;
  cv_parsing_model_request?: { model: string; note: string; requested_at: string } | null;
}

function formatTokens(n?: number) {
  const v = n ?? 0;
  if (v >= 1_000_000) return `${(v / 1_000_000).toFixed(2)}M`;
  if (v >= 1000) return `${(v / 1000).toFixed(1)}k`;
  return String(v);
}

function formatUsd(n?: number, enabled = true) {
  if (!enabled) return "-";
  return `$${(n ?? 0).toFixed(2)}`;
}

function formatCostLine(tokens?: number, llmCalls?: number, cost?: number, costEnabled = true) {
  const parts = [`${formatTokens(tokens)} tokens`, `${llmCalls ?? 0} calls`];
  if (costEnabled) parts.push(formatUsd(cost, true));
  return parts.join(", ");
}

function formatRelativeTime(value?: string) {
  if (!value) return "Never";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "Never";
  const diffMs = Date.now() - date.getTime();
  const mins = Math.floor(diffMs / 60_000);
  if (mins < 1) return "Just now";
  if (mins < 60) return `${mins}m ago`;
  const hours = Math.floor(mins / 60);
  if (hours < 24) return `${hours}h ago`;
  const days = Math.floor(hours / 24);
  if (days < 30) return `${days}d ago`;
  return date.toLocaleDateString();
}

function isInactive24h(value?: string) {
  if (!value) return true;
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return true;
  return Date.now() - date.getTime() > 24 * 60 * 60 * 1000;
}

type AccessLevel = "free" | "plan" | "limited" | "full" | "temp_12h" | "temp_1d";

interface EditForm {
  plan_id?: string;
  plan_days?: string;
  plan_paid?: string;
  access_level: AccessLevel;
  // The admin pressed a timed button: restart it, even if a pass is already running.
  restart?: boolean;
  // "" represents a field the user has cleared while typing a new value -
  // it must NOT be coerced to 0 immediately, or the input becomes
  // impossible to clear (every keystroke re-adds a leading "0").
  search_limit: number | "";
  rating_limit: number | "";
  daily_token_limit: number | "";
  monthly_token_limit: number | "";
  notes: string;
}

const ACCESS_LEVELS: { value: AccessLevel; label: string }[] = [
  { value: "free", label: "Free tier" },
  { value: "plan", label: "Plan" },
  { value: "limited", label: "Custom limits" },
  { value: "full", label: "Full (permanent)" },
  { value: "temp_12h", label: "Full (12h)" },
  { value: "temp_1d", label: "Full (1 day)" },
];

function getPct(used: number, limit: number) {
  return limit > 0 ? Math.min(100, Math.round((used / limit) * 100)) : 0;
}

function isUnlimitedTokenCap(limit?: number) {
  return !limit || limit <= 0;
}

function isUserFullAccess(u: AdminUser) {
  return !!u.full_access || !!(u.full_access_until && new Date(u.full_access_until) > new Date());
}

/** "82 of 100" with a thin bar. Red once the limit is reached. */
function Usage({ used, limit, unlimited }: { used: number; limit: number; unlimited: boolean }) {
  const full = !unlimited && limit > 0 && used >= limit;
  return (
    <div className={`usr-usage${full ? " is-full" : ""}`}>
      <span>
        <b>{used.toLocaleString()}</b> {unlimited ? "no limit" : `of ${limit.toLocaleString()}`}
      </span>
      {!unlimited && (
        <ProgressBar pct={getPct(used, limit)} color={full ? "var(--danger)" : "var(--accent)"} />
      )}
    </div>
  );
}

type Access = "full" | "plan" | "limited" | "paused";
const accessOf = (u: AdminUser): Access =>
  u.suspended ? "paused" : isUserFullAccess(u) ? "full" : u.plan_id ? "plan" : "limited";

function StatusBadge({ user }: { user: AdminUser }) {
  const access = accessOf(user);
  const end = access === "plan" ? user.plan_until : user.full_access_until;
  const until = end ? ` until ${new Date(end).toLocaleDateString()}` : "";
  return (
    <span className={`usr-status is-${access}`}>
      {access === "paused"
        ? "Paused"
        : access === "full"
          ? `Full access${until}`
          : access === "plan"
            ? `${user.plan_name}${until}`
            : "Free tier"}
    </span>
  );
}

/** The three jobs a user can have an own model for. */
const USER_MODELS = [
  { purpose: "rating", label: "Job rating", field: "rating" },
  { purpose: "apply_pack", label: "CV and cover letter", field: "apply_pack" },
  { purpose: "cv_parsing", label: "CV reading", field: "cv_parsing" },
] as const;
type UserPurpose = (typeof USER_MODELS)[number]["purpose"];
const requestsOf = (u: AdminUser) =>
  USER_MODELS.flatMap((m) => {
    const request = u[`${m.field}_model_request`];
    return request ? [{ ...m, request }] : [];
  });

export interface UserFilter {
  term: string;
  show: Access | "all" | "asked";
  seen: "any" | "day" | "week" | "quiet";
  usage: "any" | "limit" | "recharged";
}
const DAY = 24 * 60 * 60 * 1000;
export function matchesUser(u: AdminUser, f: UserFilter, now = Date.now()) {
  const text = `${u.name || ""} ${u.email || ""} ${u.admin_notes || ""}`.toLowerCase();
  const idle = u.last_active_at ? now - new Date(u.last_active_at).getTime() : Infinity;
  const full = isUserFullAccess(u);
  return (
    text.includes(f.term.trim().toLowerCase()) &&
    (f.show === "all" ||
      (f.show === "asked" ? requestsOf(u).length > 0 : accessOf(u) === f.show)) &&
    (f.seen === "any" ||
      (f.seen === "day" ? idle <= DAY : f.seen === "week" ? idle <= 7 * DAY : idle > 30 * DAY)) &&
    (f.usage === "any" ||
      (f.usage === "recharged"
        ? (u.topup_credits_remaining ?? 0) > 0
        : (!full && u.search_limit > 0 && u.searches_used >= u.search_limit) ||
          (!noCreditCap(u) && creditsToday(u) >= creditsPerDay(u))))
  );
}

function UserEditForm({
  form,
  setForm,
  plans,
  onSave,
  onCancel,
}: {
  form: EditForm;
  setForm: (form: EditForm) => void;
  plans: Plan[];
  onSave: () => void;
  onCancel: () => void;
}) {
  const handleAccessLevelChange = (level: AccessLevel) => {
    // The limits stay as they are: only "Custom limits" sends them.
    setForm({ ...form, access_level: level, restart: level.startsWith("temp_") });
  };

  return (
    <div>
      <div
        style={{
          display: "flex",
          flexWrap: "wrap",
          gap: "var(--space-2)",
          marginBottom: "var(--space-4)",
        }}
      >
        {ACCESS_LEVELS.map(({ value, label }) => (
          <button
            key={value}
            type="button"
            className={`admin-access-btn${form.access_level === value ? " is-active" : ""}`}
            onClick={() => handleAccessLevelChange(value)}
          >
            {label}
          </button>
        ))}
      </div>

      {(form.access_level === "full" ||
        form.access_level === "temp_12h" ||
        form.access_level === "temp_1d") && (
        <div
          style={{
            fontSize: "var(--text-sm)",
            color: "var(--success)",
            background: "var(--success-bg)",
            border: "1px solid var(--success-border)",
            borderRadius: "var(--radius-sm)",
            padding: "10px 12px",
            marginBottom: "var(--space-4)",
          }}
        >
          {form.access_level === "full"
            ? "Full access grants unlimited searches, ratings, and AI tokens."
            : form.restart
              ? `Saving starts it now: ${form.access_level === "temp_12h" ? "12 hours" : "1 day"} from now.`
              : "Temporary full access for the selected period."}
        </div>
      )}

      <div style={{ marginBottom: "var(--space-4)" }}>
        <label className="label">Notes</label>
        <input
          value={form.notes}
          onChange={(e) => setForm({ ...form, notes: e.target.value })}
          className="input"
          placeholder="Internal notes..."
        />
      </div>

      {form.access_level === "free" && (
        <p style={{ fontSize: "var(--text-sm)", color: "var(--text-secondary)" }}>
          Removes this user's private limits. They get the normal free tier.
        </p>
      )}

      {form.access_level === "plan" &&
        (plans.length === 0 ? (
          <p className="ad-note" style={{ marginBottom: 16 }}>
            No plans yet. Add one under <a href="#plans">Plans and offers</a>.
          </p>
        ) : (
          <div className="ops-field-row">
            <label className="ops-field">
              <span>Plan</span>
              <select
                className="input"
                value={form.plan_id || ""}
                onChange={(e) => setForm({ ...form, plan_id: e.target.value })}
              >
                <option value="">Pick one</option>
                {plans.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}, {p.daily_credits.toLocaleString()} a day
                  </option>
                ))}
              </select>
            </label>
            <label className="ops-field">
              <span>For how long</span>
              <select
                className="input"
                value={form.plan_days || ""}
                onChange={(e) => setForm({ ...form, plan_days: e.target.value })}
              >
                <option value="">No end date</option>
                <option value="7">7 days</option>
                <option value="30">30 days</option>
                <option value="90">90 days</option>
                <option value="365">1 year</option>
              </select>
            </label>
            <label className="ops-field">
              <span>Paid, USD (empty: a gift)</span>
              <input
                className="input"
                type="number"
                min="0"
                step="0.01"
                value={form.plan_paid || ""}
                onChange={(e) => setForm({ ...form, plan_paid: e.target.value })}
              />
            </label>
          </div>
        ))}

      {form.access_level === "limited" && (
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(140px, 1fr))",
            gap: "var(--space-3)",
            marginBottom: "var(--space-4)",
          }}
        >
          <div>
            <label className="label">Search limit</label>
            <input
              type="number"
              value={form.search_limit}
              onChange={(e) =>
                setForm({
                  ...form,
                  search_limit: e.target.value === "" ? "" : parseInt(e.target.value, 10),
                })
              }
              onBlur={() => form.search_limit === "" && setForm({ ...form, search_limit: 0 })}
              className="input"
            />
          </div>
          <div>
            <label className="label">Free credits per day</label>
            <input
              type="number"
              value={form.daily_token_limit === "" ? "" : Math.round(form.daily_token_limit / 1000)}
              onChange={(e) =>
                setForm({
                  ...form,
                  daily_token_limit:
                    e.target.value === "" ? "" : parseInt(e.target.value, 10) * 1000,
                })
              }
              className="input"
              min={1}
            />
          </div>
          <div>
            <label className="label">Free credits per month</label>
            <input
              type="number"
              value={
                form.monthly_token_limit === "" ? "" : Math.round(form.monthly_token_limit / 1000)
              }
              onChange={(e) =>
                setForm({
                  ...form,
                  monthly_token_limit:
                    e.target.value === "" ? "" : parseInt(e.target.value, 10) * 1000,
                })
              }
              className="input"
              min={1}
            />
          </div>
        </div>
      )}

      <div style={{ display: "flex", gap: "var(--space-2)", flexWrap: "wrap" }}>
        <button type="button" onClick={onSave} className="btn btn-primary">
          Save changes
        </button>
        <button type="button" onClick={onCancel} className="btn btn-ghost">
          Cancel
        </button>
      </div>
    </div>
  );
}

const credits = (tokens: number) => Math.floor(tokens / 1000).toLocaleString();

const creditsToday = (u: AdminUser) =>
  Math.floor((u.daily_tokens_used ?? u.ai_usage?.today?.total_tokens ?? 0) / 1000);
const creditsPerDay = (u: AdminUser) =>
  Math.floor((u.daily_token_limit ?? DEFAULT_DAILY_TOKEN_LIMIT) / 1000);
const noCreditCap = (u: AdminUser) =>
  isUserFullAccess(u) || isUnlimitedTokenCap(u.daily_token_limit);

function RechargeBox({
  user,
  basePath,
  onChanged,
}: {
  user: AdminUser;
  basePath: string;
  onChanged: () => void;
}) {
  const [credits, setCredits] = useState<number | "">("");
  const [months, setMonths] = useState<string>("");
  const [paid, setPaid] = useState<string>("");
  const [busy, setBusy] = useState(false);
  const left = user.topup_credits_remaining ?? 0;
  // One key until a grant succeeds, so sending it again adds once. Kept when a value changes:
  // the server then refuses, because the first values may be saved already.
  const grantKey = useRef("");
  const exp = user.topup_expires_at;
  const add = async () => {
    if (!credits || credits <= 0) return;
    setBusy(true);
    try {
      grantKey.current ||= crypto.randomUUID();
      await adminApi.addCredits(basePath, user.id, {
        key: grantKey.current,
        credits,
        months: months ? parseInt(months, 10) : null,
        paid_usd: paid === "" ? null : Number(paid),
      });
      grantKey.current = "";
      toast.success(`Added ${credits} credits`);
      setCredits("");
      setPaid("");
      onChanged();
    } catch (err) {
      toast.error(getErrorDetail(err) || "Could not add credits", { duration: 10000 });
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="usr-sec">
      <h4>Recharge credits</h4>
      <p className="ad-muted">
        Balance: <strong>{left.toLocaleString()} credits</strong>
        {left > 0
          ? exp
            ? `, valid until ${new Date(exp).toLocaleDateString()}`
            : ", lifetime"
          : ""}
        . Spent only after the free daily allowance runs out. 1 credit = 1,000 tokens.
      </p>
      <div className="ad-filters">
        <input
          type="number"
          min={1}
          className="input"
          placeholder="Credits"
          value={credits}
          onChange={(e) => setCredits(e.target.value === "" ? "" : parseInt(e.target.value, 10))}
        />
        <select className="input" value={months} onChange={(e) => setMonths(e.target.value)}>
          <option value="">Lifetime</option>
          <option value="1">Valid 1 month</option>
          <option value="3">Valid 3 months</option>
          <option value="12">Valid 12 months</option>
        </select>
        <input
          type="number"
          min={0}
          step="0.01"
          className="input"
          placeholder="Paid, USD (blank = gift)"
          aria-label="Amount the user paid in USD"
          value={paid}
          onChange={(e) => setPaid(e.target.value)}
        />
        <button type="button" className="btn btn-primary" disabled={busy || !credits} onClick={add}>
          Add credits
        </button>
      </div>
    </section>
  );
}

export function buildFormFromUser(u: AdminUser): EditForm {
  let level: AccessLevel = u.plan_id ? "plan" : "limited";
  if (u.full_access) level = "full";
  // A grant that has ended is not temporary access any more.
  else if (u.full_access_until && Date.parse(u.full_access_until) > Date.now()) level = "temp_12h";
  return {
    access_level: level,
    search_limit: u.search_limit,
    rating_limit: u.rating_limit,
    daily_token_limit: u.daily_token_limit ?? DEFAULT_DAILY_TOKEN_LIMIT,
    monthly_token_limit: u.monthly_token_limit ?? 0,
    notes: u.admin_notes || "",
    plan_id: u.plan_id || "",
  };
}

const LIMIT_KEYS = [
  "search_limit",
  "rating_limit",
  "daily_token_limit",
  "monthly_token_limit",
] as const;

// Send only what the admin changed, so saving a note never touches credits or unlimited time.
export function buildAccessPayload(form: EditForm, before: EditForm): Record<string, unknown> {
  const payload: Record<string, unknown> = {};
  if (form.notes !== before.notes) payload.notes = form.notes;
  const level = form.access_level;
  if (level === "plan") return payload; // the plan has its own request
  const levelChanged = level !== before.access_level;
  if (level === "full") {
    if (levelChanged) payload.full_access = true;
  } else if (level === "temp_12h" || level === "temp_1d") {
    if (levelChanged || form.restart)
      payload.full_access_duration_hours = level === "temp_12h" ? 12 : 24;
  } else {
    if (levelChanged) payload.full_access = false;
    // The server drops the private limits, so no number here can pin or unlimit the user.
    if (level === "free") payload.reset_limits = true;
    else
      for (const key of LIMIT_KEYS) {
        // An empty field is never sent as 0.
        if (form[key] !== "" && form[key] !== before[key]) payload[key] = form[key];
      }
  }
  return payload;
}

function UserDetailModal({
  user,
  basePath,
  plans,
  onGive,
  onDismiss,
  onClose,
  onChanged,
}: {
  user: AdminUser;
  basePath: string;
  plans: Plan[];
  onGive: (purpose: UserPurpose) => void;
  onDismiss: (user: AdminUser, purpose: UserPurpose) => void;
  onClose: () => void;
  onChanged: () => void;
}) {
  const [editingAccess, setEditingAccess] = useState(false);
  const [form, setForm] = useState<EditForm>(() => buildFormFromUser(user));
  const [busy, setBusy] = useState(false);
  const planKey = useRef(""); // as grantKey above

  useEffect(() => {
    setForm(buildFormFromUser(user));
    setEditingAccess(false);
  }, [user.id]);

  const saveAccess = async () => {
    const limited = form.access_level === "limited";
    if (limited && (form.daily_token_limit === "" || form.monthly_token_limit === "")) {
      toast.error("Enter free credits per day and per month.");
      return;
    }
    const before = buildFormFromUser(user);
    const onPlan = form.access_level === "plan";
    if (onPlan && !form.plan_id) {
      toast.error("Pick a plan.");
      return;
    }
    setBusy(true);
    try {
      if (onPlan && (form.plan_id !== before.plan_id || form.plan_days || form.plan_paid))
        await adminApi.setUserPlan(basePath, user.id, {
          key: (planKey.current ||= crypto.randomUUID()),
          plan_id: form.plan_id!,
          days: form.plan_days ? Number(form.plan_days) : null,
          paid_usd: form.plan_paid ? Number(form.plan_paid) : null,
        });
      const payload = buildAccessPayload(form, before);
      const res =
        onPlan && !Object.keys(payload).length
          ? null
          : await adminApi.updateAccess(basePath, user.id, payload);
      const until = payload.full_access_duration_hours ? res?.full_access_until : null;
      toast.success(
        until
          ? `Access updated. Full access ends ${new Date(until).toLocaleString()}`
          : "Access updated",
      );
      planKey.current = "";
      setForm((f) => ({ ...f, restart: false }));
      setEditingAccess(false);
      onChanged();
    } catch (err) {
      toast.error(getErrorDetail(err) || "Failed to update access", { duration: 10000 });
    } finally {
      setBusy(false);
    }
  };

  const toggleSuspend = async () => {
    if (!user.suspended) {
      const reason = window.prompt("Reason for pausing this account (optional):") || "";
      if (
        !window.confirm(
          `Pause ${user.email}? They'll be logged out immediately and blocked from logging in, searching, or rating until reactivated.`,
        )
      )
        return;
      setBusy(true);
      try {
        await adminApi.suspendUser(basePath, user.id, { suspended: true, reason });
        toast.success(`Paused ${user.email}`);
        onChanged();
      } catch (err) {
        toast.error(getErrorDetail(err) || "Failed to pause user");
      } finally {
        setBusy(false);
      }
    } else {
      setBusy(true);
      try {
        await adminApi.suspendUser(basePath, user.id, { suspended: false });
        toast.success(`Reactivated ${user.email}`);
        onChanged();
      } catch {
        toast.error("Failed to reactivate user");
      } finally {
        setBusy(false);
      }
    }
  };

  const handleDelete = async () => {
    if (
      !window.confirm(
        `Permanently delete ${user.email} and every job crawled for them? This cannot be undone.`,
      )
    )
      return;
    setBusy(true);
    try {
      const res = await adminApi.deleteUser(basePath, user.id);
      toast.success(`Deleted ${res.deleted_user} (${res.deleted_jobs} jobs)`);
      onChanged();
      onClose();
    } catch (err) {
      toast.error(getErrorDetail(err) || "Failed to delete user");
    } finally {
      setBusy(false);
    }
  };

  const month = user.ai_usage?.this_month;
  const life = user.ai_usage?.lifetime;
  const facts: [string, string][] = [
    ["Joined", user.created_at ? new Date(user.created_at).toLocaleDateString() : "Unknown"],
    ["Last active", formatRelativeTime(user.last_active_at)],
    ["Last login", formatRelativeTime(user.last_login_at)],
    ["Last own search", formatRelativeTime(user.last_search_at)],
    ["Last own rating", formatRelativeTime(user.last_manual_rate_at)],
    [
      "AI this month",
      formatCostLine(
        month?.total_tokens,
        month?.llm_calls,
        month?.estimated_cost_usd,
        user.ai_usage?.cost_estimation_enabled,
      ),
    ],
    [
      "AI in total",
      formatCostLine(
        life?.total_tokens,
        life?.llm_calls,
        life?.estimated_cost_usd,
        user.ai_usage?.cost_estimation_enabled,
      ),
    ],
  ];
  return (
    <Drawer
      title={user.name || user.email}
      onClose={onClose}
      sub={
        <>
          <p>{user.email}</p>
          <StatusBadge user={user} />
        </>
      }
    >
      {user.suspended && (
        <p className="ad-note is-bad">
          Paused {formatRelativeTime(user.suspended_at)}
          {user.suspended_reason ? `: ${user.suspended_reason}` : ""}
        </p>
      )}

      <section className="usr-sec">
        <h4>Today</h4>
        <div className="usr-today">
          <div>
            <span className="ad-muted">Searches</span>
            <Usage
              used={user.searches_used}
              limit={user.search_limit}
              unlimited={isUserFullAccess(user)}
            />
          </div>
          <div>
            <span className="ad-muted">AI credits</span>
            <Usage
              used={creditsToday(user)}
              limit={creditsPerDay(user)}
              unlimited={noCreditCap(user)}
            />
          </div>
        </div>
      </section>

      <section className="usr-sec">
        <h4>
          Access
          {!editingAccess && (
            <button
              type="button"
              onClick={() => {
                // Start from what the user has now, not from an earlier edit.
                setForm(buildFormFromUser(user));
                setEditingAccess(true);
              }}
              className="ad-btn ad-btn-sm"
            >
              Manage access
            </button>
          )}
        </h4>
        {editingAccess ? (
          <UserEditForm
            form={form}
            setForm={setForm}
            plans={plans}
            onSave={saveAccess}
            onCancel={() => setEditingAccess(false)}
          />
        ) : (
          <p className="ad-muted">{user.admin_notes || "No notes."}</p>
        )}
      </section>

      <RechargeBox user={user} basePath={basePath} onChanged={onChanged} />

      <section className="usr-sec">
        <h4>AI models</h4>
        {USER_MODELS.map((m) => {
          const own = [user[`${m.field}_provider`], user[`${m.field}_model`]].filter(Boolean);
          const request = user[`${m.field}_model_request`];
          return (
            <div key={m.purpose} className="usr-model">
              <div>
                {m.label}
                <div className="ad-muted">
                  {own.length
                    ? `${providerName(own[0]!)}${own[1] ? `, ${own[1]}` : ""}`
                    : "Same as everyone"}
                </div>
                {request && (
                  <div className="usr-asked">
                    Asked for <strong>{request.model}</strong>
                    {request.note ? `: "${request.note}"` : ""}
                  </div>
                )}
              </div>
              <span className="usr-model-do">
                {request && (
                  <button
                    type="button"
                    className="ad-btn ad-btn-sm"
                    onClick={() => onDismiss(user, m.purpose)}
                  >
                    Dismiss
                  </button>
                )}
                <button
                  type="button"
                  className="ad-btn ad-btn-sm"
                  onClick={() => onGive(m.purpose)}
                  aria-label={`Change the ${m.label} model`}
                >
                  {request ? "Give a model" : "Change"}
                </button>
              </span>
            </div>
          );
        })}
      </section>

      <section className="usr-sec">
        <h4>Activity</h4>
        <dl className="usr-facts">
          {facts.map(([k, v]) => (
            <div key={k}>
              <dt>{k}</dt>
              <dd>{v}</dd>
            </div>
          ))}
        </dl>
      </section>

      <section className="usr-sec">
        <h4>Pause or delete</h4>
        <div className="ad-filters">
          <button type="button" onClick={toggleSuspend} disabled={busy} className="ad-btn">
            <Ban size={14} aria-hidden="true" />
            {user.suspended ? "Reactivate account" : "Pause account"}
          </button>
          <button type="button" onClick={handleDelete} disabled={busy} className="btn btn-danger">
            <Trash2 size={14} aria-hidden="true" />
            Delete account
          </button>
        </div>
      </section>
    </Drawer>
  );
}

// Cleanup never deletes applied, saved or offer jobs, so only Rejected can be picked.
const JOB_STATUSES = ["REJECTED"] as const;

type FilterType =
  "all" | "old" | "unrated" | "low_score" | "below_score" | "by_status" | "auto_rejected";

const FILTER_OPTIONS: {
  value: FilterType;
  label: string;
  desc: string;
  icon: React.ReactNode;
  danger?: boolean;
}[] = [
  {
    value: "old",
    label: "Old jobs",
    desc: "Crawled more than N days ago",
    icon: <Clock size={18} />,
  },
  { value: "unrated", label: "Unrated", desc: "No AI rating stored yet", icon: <Star size={18} /> },
  {
    value: "low_score",
    label: "Low-scored",
    desc: "Score ≤ N (includes 0)",
    icon: <TrendingDown size={18} />,
  },
  {
    value: "below_score",
    label: "Below 6",
    desc: "Score 0 or rated below 6/10",
    icon: <TrendingDown size={18} />,
  },
  {
    value: "by_status",
    label: "Rejected",
    desc: "Jobs the user moved to Rejected",
    icon: <Layers size={18} />,
  },
  {
    value: "auto_rejected",
    label: "Auto-rejected",
    desc: "Hard disqualifiers flagged by AI",
    icon: <Ban size={18} />,
  },
  {
    value: "all",
    label: "All jobs",
    desc: "Every job the user has not worked on",
    icon: <Database size={18} />,
    danger: true,
  },
];

function ForceRerateAllPanel() {
  const [confirmed, setConfirmed] = useState(false);
  const [loading, setLoading] = useState(false);

  const handleForceRerate = async () => {
    if (!confirmed) return;
    setLoading(true);
    try {
      const res = await jobsApi.rateAllForce();
      toast.success(res.message || `Re-rating ${res.queued} jobs in background`);
      setConfirmed(false);
    } catch (err: any) {
      toast.error(err?.response?.data?.detail || "Failed to start force re-rate");
    } finally {
      setLoading(false);
    }
  };

  return (
    <div
      className="card"
      style={{
        padding: "16px 20px",
        marginTop: "var(--space-6)",
        display: "flex",
        alignItems: "center",
        gap: "var(--space-3)",
        flexWrap: "wrap",
      }}
    >
      <div
        style={{
          width: 32,
          height: 32,
          borderRadius: "var(--radius-sm)",
          background: "var(--danger-bg)",
          border: "1px solid var(--danger-border)",
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          flexShrink: 0,
        }}
      >
        <RefreshCw size={15} style={{ color: "var(--danger)" }} />
      </div>
      <div style={{ flex: 1, minWidth: 220 }}>
        <div style={{ fontSize: "var(--text-base)", fontWeight: 600, color: "var(--text)" }}>
          Force re-rate all my saved jobs
        </div>
        <div style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)" }}>
          Re-runs the AI rating on every job you've already scored (admin-only, use after a
          rating-logic fix). Overwrites existing scores.
        </div>
      </div>
      <label
        style={{
          display: "flex",
          alignItems: "center",
          gap: "var(--space-2)",
          fontSize: "var(--text-xs)",
          color: "var(--text-secondary)",
        }}
      >
        <input
          type="checkbox"
          checked={confirmed}
          onChange={(e) => setConfirmed(e.target.checked)}
        />
        I understand this overwrites existing ratings
      </label>
      <button
        type="button"
        className="btn btn-danger"
        disabled={!confirmed || loading}
        onClick={handleForceRerate}
        style={{ gap: "var(--space-2)" }}
      >
        <RefreshCw size={14} />
        {loading ? "Starting…" : "Re-rate all"}
      </button>
    </div>
  );
}

function JobCleanupPanel({ users, basePath }: { users: AdminUser[]; basePath: string }) {
  const [open, setOpen] = useState(false);
  const [userId, setUserId] = useState("");
  const [filterType, setFilterType] = useState<FilterType>("old");
  const [olderThanDays, setOlderThanDays] = useState<number | "">(30);
  const [maxScore, setMaxScore] = useState<number | "">(3);
  const [minScore, setMinScore] = useState<number | "">(6);
  const [selectedStatuses, setSelectedStatuses] = useState<string[]>(["REJECTED"]);
  const [preview, setPreview] = useState<{ count: number; email: string } | null>(null);
  const [loading, setLoading] = useState(false);
  const [confirmed, setConfirmed] = useState(false);

  const resetPreview = () => {
    setPreview(null);
    setConfirmed(false);
  };

  const toggleStatus = (s: string) =>
    setSelectedStatuses((prev) => (prev.includes(s) ? prev.filter((x) => x !== s) : [...prev, s]));

  const buildPayload = (dry: boolean) => ({
    user_id: userId,
    filter_type: filterType,
    older_than_days: filterType === "old" ? olderThanDays || 1 : undefined,
    max_score: filterType === "low_score" ? maxScore || 0 : undefined,
    min_score: filterType === "below_score" ? minScore || 6 : undefined,
    statuses: filterType === "by_status" ? selectedStatuses : undefined,
    dry_run: dry,
  });

  const handlePreview = async () => {
    if (!userId) return toast.error("Select a user first");
    if (filterType === "by_status" && selectedStatuses.length === 0)
      return toast.error("Select at least one status");
    setLoading(true);
    resetPreview();
    try {
      const res = await adminApi.cleanupJobs(basePath, buildPayload(true));
      setPreview({ count: res.would_delete ?? 0, email: res.target_email ?? "" });
    } catch {
      toast.error("Preview failed");
    } finally {
      setLoading(false);
    }
  };

  const handleDelete = async () => {
    if (!preview || !confirmed) return;
    setLoading(true);
    try {
      const res = await adminApi.cleanupJobs(basePath, buildPayload(false));
      toast.success(`Deleted ${res.deleted} jobs for ${res.target_email}`);
      resetPreview();
      setConfirmed(false);
    } catch {
      toast.error("Deletion failed");
    } finally {
      setLoading(false);
    }
  };

  const selectedOpt = FILTER_OPTIONS.find((o) => o.value === filterType)!;

  return (
    <div className="card" style={{ padding: 0, marginTop: "var(--space-6)", overflow: "hidden" }}>
      {/* Header toggle */}
      <button
        onClick={() => setOpen((o) => !o)}
        style={{
          width: "100%",
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          padding: "16px 20px",
          background: "none",
          border: "none",
          cursor: "pointer",
          gap: "var(--space-3)",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", gap: "var(--space-3)" }}>
          <div
            style={{
              width: 32,
              height: 32,
              borderRadius: "var(--radius-sm)",
              background: "var(--danger-bg)",
              border: "1px solid var(--danger-border)",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              flexShrink: 0,
            }}
          >
            <Trash2 size={15} style={{ color: "var(--danger)" }} />
          </div>
          <div style={{ textAlign: "left" }}>
            <div style={{ fontSize: "var(--text-base)", fontWeight: 600, color: "var(--text)" }}>
              Job database cleanup
            </div>
            <div style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)" }}>
              Permanently delete jobs, scoped per user, cannot be undone
            </div>
          </div>
        </div>
        {open ? (
          <ChevronUp size={16} style={{ color: "var(--text-muted)" }} />
        ) : (
          <ChevronDown size={16} style={{ color: "var(--text-muted)" }} />
        )}
      </button>

      {open && (
        <div style={{ borderTop: "1px solid var(--border)" }}>
          {/* Step 1 - User */}
          <div style={{ padding: "20px 20px 0" }}>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "var(--space-2)",
                marginBottom: "var(--space-3)",
              }}
            >
              <span
                style={{
                  width: 20,
                  height: 20,
                  borderRadius: "50%",
                  background: "var(--accent)",
                  color: "#fff",
                  fontSize: "var(--text-xs)",
                  fontWeight: 700,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  flexShrink: 0,
                }}
              >
                1
              </span>
              <span style={{ fontSize: "var(--text-sm)", fontWeight: 600, color: "var(--text)" }}>
                Select user
              </span>
            </div>
            <select
              value={userId}
              onChange={(e) => {
                setUserId(e.target.value);
                resetPreview();
              }}
              className="input"
              style={{ maxWidth: 360 }}
            >
              <option value="">Select a user…</option>
              {users.map((u) => (
                <option key={u.id} value={u.id}>
                  {u.name} · {u.email}
                </option>
              ))}
            </select>
          </div>

          {/* Step 2 - Filter cards */}
          <div style={{ padding: "20px 20px 0" }}>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "var(--space-2)",
                marginBottom: "var(--space-3)",
              }}
            >
              <span
                style={{
                  width: 20,
                  height: 20,
                  borderRadius: "50%",
                  background: "var(--accent)",
                  color: "#fff",
                  fontSize: "var(--text-xs)",
                  fontWeight: 700,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  flexShrink: 0,
                }}
              >
                2
              </span>
              <span style={{ fontSize: "var(--text-sm)", fontWeight: 600, color: "var(--text)" }}>
                Choose filter
              </span>
            </div>
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fill, minmax(160px, 1fr))",
                gap: "var(--space-2)",
              }}
            >
              {FILTER_OPTIONS.map((opt) => {
                const active = filterType === opt.value;
                const borderColor = active
                  ? opt.danger
                    ? "var(--danger)"
                    : "var(--accent)"
                  : "var(--border)";
                const bgColor = active
                  ? opt.danger
                    ? "var(--danger-bg)"
                    : "var(--accent-light)"
                  : "var(--bg-secondary)";
                const iconColor = active
                  ? opt.danger
                    ? "var(--danger)"
                    : "var(--accent)"
                  : "var(--text-muted)";
                const textColor = active
                  ? opt.danger
                    ? "var(--danger)"
                    : "var(--accent)"
                  : "var(--text)";

                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => {
                      setFilterType(opt.value);
                      resetPreview();
                    }}
                    style={{
                      padding: "12px 14px",
                      borderRadius: "var(--radius)",
                      border: `1.5px solid ${borderColor}`,
                      background: bgColor,
                      cursor: "pointer",
                      textAlign: "left",
                      transition: "all 0.15s",
                    }}
                  >
                    <div style={{ color: iconColor, marginBottom: "var(--space-2)" }}>
                      {opt.icon}
                    </div>
                    <div
                      style={{
                        fontSize: "var(--text-sm)",
                        fontWeight: 600,
                        color: textColor,
                        marginBottom: 2,
                      }}
                    >
                      {opt.label}
                    </div>
                    <div
                      style={{
                        fontSize: "var(--text-xs)",
                        color: "var(--text-muted)",
                        lineHeight: 1.4,
                      }}
                    >
                      {opt.desc}
                    </div>
                  </button>
                );
              })}
            </div>
          </div>

          {/* Step 3 - Options for selected filter */}
          <div style={{ padding: "20px 20px 0" }}>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "var(--space-2)",
                marginBottom: "var(--space-3)",
              }}
            >
              <span
                style={{
                  width: 20,
                  height: 20,
                  borderRadius: "50%",
                  background: "var(--accent)",
                  color: "#fff",
                  fontSize: "var(--text-xs)",
                  fontWeight: 700,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  flexShrink: 0,
                }}
              >
                3
              </span>
              <span style={{ fontSize: "var(--text-sm)", fontWeight: 600, color: "var(--text)" }}>
                Configure:{" "}
                <span style={{ fontWeight: 400, color: "var(--text-muted)" }}>
                  {selectedOpt.label}
                </span>
              </span>
            </div>

            {filterType === "all" && (
              <div
                style={{
                  display: "flex",
                  alignItems: "flex-start",
                  gap: "var(--space-3)",
                  padding: "12px 14px",
                  borderRadius: "var(--radius)",
                  background: "var(--danger-bg)",
                  border: "1px solid var(--danger-border)",
                  marginBottom: "var(--space-1)",
                }}
              >
                <AlertTriangle
                  size={15}
                  style={{ color: "var(--danger)", flexShrink: 0, marginTop: 1 }}
                />
                <p
                  style={{
                    margin: 0,
                    fontSize: "var(--text-sm)",
                    color: "var(--danger)",
                    lineHeight: 1.5,
                  }}
                >
                  This will delete <strong>every</strong> job crawled by the selected user. There is
                  no undo.
                </p>
              </div>
            )}

            {filterType === "old" && (
              <div style={{ display: "flex", alignItems: "center", gap: "var(--space-3)" }}>
                <span style={{ fontSize: "var(--text-sm)", color: "var(--text-secondary)" }}>
                  Crawled more than
                </span>
                <input
                  type="number"
                  value={olderThanDays}
                  min={1}
                  onChange={(e) => {
                    setOlderThanDays(e.target.value === "" ? "" : parseInt(e.target.value, 10));
                    resetPreview();
                  }}
                  onBlur={() => olderThanDays === "" && setOlderThanDays(1)}
                  className="input"
                  style={{ maxWidth: 80, textAlign: "center" }}
                />
                <span style={{ fontSize: "var(--text-sm)", color: "var(--text-secondary)" }}>
                  days ago
                </span>
              </div>
            )}

            {filterType === "low_score" && (
              <div style={{ display: "flex", alignItems: "center", gap: "var(--space-3)" }}>
                <span style={{ fontSize: "var(--text-sm)", color: "var(--text-secondary)" }}>
                  AI score ≤
                </span>
                <input
                  type="number"
                  value={maxScore}
                  min={0}
                  max={9}
                  onChange={(e) => {
                    setMaxScore(e.target.value === "" ? "" : parseInt(e.target.value, 10));
                    resetPreview();
                  }}
                  onBlur={() => maxScore === "" && setMaxScore(0)}
                  className="input"
                  style={{ maxWidth: 70, textAlign: "center" }}
                />
                <span style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)" }}>
                  out of 10 (0–9)
                </span>
              </div>
            )}

            {filterType === "below_score" && (
              <div
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "var(--space-3)",
                  flexWrap: "wrap",
                }}
              >
                <span style={{ fontSize: "var(--text-sm)", color: "var(--text-secondary)" }}>
                  Delete jobs scored below
                </span>
                <input
                  type="number"
                  value={minScore}
                  min={2}
                  max={10}
                  onChange={(e) => {
                    setMinScore(e.target.value === "" ? "" : parseInt(e.target.value, 10));
                    resetPreview();
                  }}
                  onBlur={() => minScore === "" && setMinScore(6)}
                  className="input"
                  style={{ maxWidth: 70, textAlign: "center" }}
                />
                <span style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)" }}>
                  / 10 (includes score 0, failed or weak fits)
                </span>
              </div>
            )}

            {filterType === "by_status" && (
              <div>
                <p
                  style={{
                    margin: "0 0 10px",
                    fontSize: "var(--text-xs)",
                    color: "var(--text-muted)",
                  }}
                >
                  Select statuses to include in deletion:
                </p>
                <div style={{ display: "flex", flexWrap: "wrap", gap: "var(--space-2)" }}>
                  {JOB_STATUSES.map((s) => {
                    const checked = selectedStatuses.includes(s);
                    return (
                      <button
                        key={s}
                        type="button"
                        onClick={() => {
                          toggleStatus(s);
                          resetPreview();
                        }}
                        style={{
                          padding: "5px 12px",
                          borderRadius: "var(--radius-pill)",
                          border: checked ? "1.5px solid var(--danger)" : "1px solid var(--border)",
                          background: checked ? "var(--danger-bg)" : "var(--bg-secondary)",
                          color: checked ? "var(--danger)" : "var(--text-secondary)",
                          fontSize: "var(--text-xs)",
                          fontWeight: checked ? 600 : 400,
                          cursor: "pointer",
                          transition: "all 0.15s",
                        }}
                      >
                        {s.replace("_", " ")}
                      </button>
                    );
                  })}
                </div>
              </div>
            )}

            {(filterType === "unrated" || filterType === "auto_rejected") && (
              <p style={{ margin: 0, fontSize: "var(--text-sm)", color: "var(--text-secondary)" }}>
                No extra configuration needed. Preview to see how many match.
              </p>
            )}
          </div>

          {/* Step 4 - Preview + confirm */}
          <div style={{ padding: "20px" }}>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "var(--space-2)",
                marginBottom: "var(--space-4)",
              }}
            >
              <span
                style={{
                  width: 20,
                  height: 20,
                  borderRadius: "50%",
                  background: preview && preview.count > 0 ? "var(--danger)" : "var(--accent)",
                  color: "#fff",
                  fontSize: "var(--text-xs)",
                  fontWeight: 700,
                  display: "flex",
                  alignItems: "center",
                  justifyContent: "center",
                  flexShrink: 0,
                }}
              >
                4
              </span>
              <span style={{ fontSize: "var(--text-sm)", fontWeight: 600, color: "var(--text)" }}>
                Preview & confirm
              </span>
            </div>

            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "var(--space-3)",
                flexWrap: "wrap",
              }}
            >
              <button
                type="button"
                onClick={handlePreview}
                disabled={loading || !userId}
                className="btn btn-secondary"
                style={{ fontSize: "var(--text-sm)" }}
              >
                {loading && !preview ? "Checking..." : "Preview count"}
              </button>

              {preview !== null && (
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: "var(--space-2)",
                    padding: "8px 14px",
                    borderRadius: "var(--radius)",
                    background: preview.count > 0 ? "var(--danger-bg)" : "var(--success-bg)",
                    border: `1px solid ${preview.count > 0 ? "var(--danger-border)" : "var(--success-border)"}`,
                  }}
                >
                  {preview.count > 0 ? (
                    <AlertTriangle size={14} style={{ color: "var(--danger)", flexShrink: 0 }} />
                  ) : null}
                  <span
                    style={{
                      fontSize: "var(--text-sm)",
                      fontWeight: 600,
                      color: preview.count > 0 ? "var(--danger)" : "var(--success)",
                    }}
                  >
                    {preview.count === 0
                      ? "Nothing to delete, filter matches 0 jobs"
                      : `${preview.count} job${preview.count !== 1 ? "s" : ""} match for ${preview.email}`}
                  </span>
                </div>
              )}
            </div>

            {preview !== null && preview.count > 0 && (
              <div style={{ marginTop: "var(--space-4)" }}>
                <label
                  style={{
                    display: "flex",
                    alignItems: "flex-start",
                    gap: "var(--space-3)",
                    cursor: "pointer",
                    padding: "12px 14px",
                    borderRadius: "var(--radius-sm)",
                    border: `1px solid ${confirmed ? "var(--danger)" : "var(--border)"}`,
                    background: confirmed ? "var(--danger-bg)" : "var(--bg-secondary)",
                    transition: "all 0.15s",
                    marginBottom: "var(--space-3)",
                  }}
                >
                  <input
                    type="checkbox"
                    checked={confirmed}
                    onChange={(e) => setConfirmed(e.target.checked)}
                    style={{ marginTop: 2, accentColor: "var(--danger)" }}
                  />
                  <span
                    style={{ fontSize: "var(--text-sm)", color: "var(--text)", lineHeight: 1.5 }}
                  >
                    I understand that deleting {preview.count} job{preview.count !== 1 ? "s" : ""}{" "}
                    for <strong>{preview.email}</strong> is permanent and cannot be undone.
                  </span>
                </label>

                {confirmed && (
                  <button
                    type="button"
                    onClick={handleDelete}
                    disabled={loading}
                    className="btn btn-danger"
                    style={{ width: "100%", justifyContent: "center", gap: "var(--space-2)" }}
                  >
                    <Trash2 size={14} />
                    {loading ? "Deleting..." : `Delete ${preview.count} jobs permanently`}
                  </button>
                )}
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

export function AdminPage({ only }: { only: "users" | "models" }) {
  const { user } = useAuthStore();
  const [users, setUsers] = useState<AdminUser[]>([]);
  const [loading, setLoading] = useState(true);
  const [selectedUserId, setSelectedUserId] = useState<string | null>(null);

  const basePath = user?.adminBasePath || "";
  const [filter, setFilter] = useState<UserFilter>({
    term: "",
    show: "all",
    seen: "any",
    usage: "any",
  });
  const [giving, setGiving] = useState<{ userId: string; purpose: UserPurpose } | null>(null);
  const [saving, setSaving] = useState(false);
  const [plans, setPlans] = useState<Plan[]>([]);
  useEffect(() => {
    if (only !== "users" || !basePath) return;
    adminApi
      .plans(basePath)
      .then((r) => setPlans(r.plans || []))
      .catch(() => {});
  }, [only, basePath]);
  const [sort, setSort] = useState<"active" | "credits" | "name">("active");
  const [aiSummary, setAiSummary] = useState<PlatformAiSummary | null>(null);
  const [ratingModels, setRatingModels] = useState<AiModelCatalogEntry[]>([]);
  const [applyPackModels, setApplyPackModels] = useState<AiModelCatalogEntry[]>([]);
  const [cvParsingModels, setCvParsingModels] = useState<AiModelCatalogEntry[]>([]);

  const loadRatingModels = async () => {
    if (!basePath) return;
    try {
      const data = await adminApi.listAiModels(basePath, "rating");
      setRatingModels(data.models || []);
    } catch {
      /* non-fatal */
    }
  };

  const loadApplyPackModels = async () => {
    if (!basePath) return;
    try {
      const data = await adminApi.listAiModels(basePath, "apply_pack");
      setApplyPackModels(data.models || []);
    } catch {
      /* non-fatal */
    }
  };

  const loadCvParsingModels = async () => {
    if (!basePath) return;
    try {
      const data = await adminApi.listAiModels(basePath, "cv_parsing");
      setCvParsingModels(data.models || []);
    } catch {
      /* non-fatal */
    }
  };

  const loadUsers = async () => {
    if (!basePath) return;
    setLoading(true);
    try {
      const data = await adminApi.listUsers(basePath, 1, 200);
      setUsers(data.users || []);
    } catch {
      toast.error("Failed to load users");
    } finally {
      setLoading(false);
    }
  };

  const loadAiSummary = async () => {
    if (!basePath) return;
    try {
      const data = await adminApi.getAiSummary(basePath);
      setAiSummary(data);
    } catch {
      /* non-fatal */
    }
  };

  useEffect(() => {
    loadUsers();
    loadAiSummary();
    loadRatingModels();
    loadApplyPackModels();
    loadCvParsingModels();
  }, [basePath]);

  if (only === "models")
    return (
      <div className="ad-page">
        <AdminModels basePath={basePath} />
      </div>
    );

  const filteredUsers = users
    .filter((u) => matchesUser(u, filter))
    .sort((a, b) =>
      sort === "name"
        ? (a.name || a.email).localeCompare(b.name || b.email)
        : sort === "credits"
          ? creditsToday(b) - creditsToday(a)
          : (b.last_active_at || "").localeCompare(a.last_active_at || ""),
    );
  const asked = users.flatMap((u) => requestsOf(u).map((r) => ({ user: u, ...r })));
  const givingUser = users.find((u) => u.id === giving?.userId);
  const givingModel = USER_MODELS.find((m) => m.purpose === giving?.purpose);
  const give = async (provider: string, model: string) => {
    if (!giving) return;
    setSaving(true);
    try {
      await adminApi.setModel(basePath, giving.userId, {
        provider,
        model,
        purpose: giving.purpose,
      });
      toast.success(`${givingUser?.email} now uses ${model}`);
      setGiving(null);
      handleChanged();
    } catch (e) {
      toast.error(errText(e));
    } finally {
      setSaving(false);
    }
  };
  const dismiss = async (user: AdminUser, purpose: UserPurpose) => {
    try {
      await adminApi.dismissModelRequest(basePath, user.id, purpose);
      toast.success("Request closed. The user was not told.");
      handleChanged();
    } catch (e) {
      toast.error(errText(e));
    }
  };

  const selectedUser = users.find((u) => u.id === selectedUserId) || null;

  const handleChanged = async () => {
    await loadUsers();
    await loadAiSummary();
  };

  if (!user?.isAdmin) {
    return (
      <div className="page-shell admin-page" style={{ textAlign: "center", paddingTop: 60 }}>
        Access denied
      </div>
    );
  }

  const FILTERS: [UserFilter["show"], string][] = [
    ["all", "All"],
    ["limited", "Free tier"],
    ["plan", "On a plan"],
    ["full", "No limit"],
    ["paused", "Paused"],
    ["asked", "Asked for a model"],
  ];
  const budget = aiSummary?.monthly_budget_usd;

  return (
    <div className="ad-stack">
      {asked.length > 0 && (
        <section className="ad-panel">
          <header className="ad-panel-h">
            <h2>Asked for a model</h2>
            <span>What you give here is only for that user</span>
          </header>
          {asked.map((a) => (
            <div key={`${a.user.id}${a.purpose}`} className="usr-model">
              <div>
                <strong>{a.request.model}</strong> for {a.label.toLowerCase()}
                <div className="ad-muted">
                  {a.user.email}
                  {a.request.note ? `: "${a.request.note}"` : ""}
                </div>
              </div>
              <span className="usr-model-do">
                <button className="ad-btn" onClick={() => dismiss(a.user, a.purpose)}>
                  Dismiss
                </button>
                <button
                  className="btn btn-primary"
                  onClick={() => setGiving({ userId: a.user.id, purpose: a.purpose })}
                >
                  Give it
                </button>
              </span>
            </div>
          ))}
        </section>
      )}
      <section className="ad-panel">
        <div className="ops-seg usr-seg" role="group" aria-label="Show">
          {FILTERS.map(([id, label]) => (
            <button
              key={id}
              type="button"
              className={filter.show === id ? "is-on" : ""}
              aria-pressed={filter.show === id}
              onClick={() => setFilter({ ...filter, show: id })}
            >
              {label}{" "}
              <small>{users.filter((u) => matchesUser(u, { ...filter, show: id })).length}</small>
            </button>
          ))}
        </div>
        <div className="ad-filters">
          <input
            type="search"
            aria-label="Search users"
            placeholder="Search a name, email or note"
            value={filter.term}
            onChange={(e) => setFilter({ ...filter, term: e.target.value })}
            className="input"
          />
          <select
            className="input ad-pick"
            aria-label="Last active"
            value={filter.seen}
            onChange={(e) => setFilter({ ...filter, seen: e.target.value as UserFilter["seen"] })}
          >
            <option value="any">Active any time</option>
            <option value="day">Active today</option>
            <option value="week">Active this week</option>
            <option value="quiet">Not seen for 30 days</option>
          </select>
          <select
            className="input ad-pick"
            aria-label="Usage"
            value={filter.usage}
            onChange={(e) => setFilter({ ...filter, usage: e.target.value as UserFilter["usage"] })}
          >
            <option value="any">Any usage</option>
            <option value="limit">Reached a limit today</option>
            <option value="recharged">Has recharged credits</option>
          </select>
          <select
            className="input ad-pick"
            aria-label="Sort by"
            value={sort}
            onChange={(e) => setSort(e.target.value as typeof sort)}
          >
            <option value="active">Last active first</option>
            <option value="credits">Most credits today</option>
            <option value="name">Name</option>
          </select>
        </div>

        {loading && !users.length ? (
          <p className="ad-empty">Loading users...</p>
        ) : filteredUsers.length === 0 ? (
          <p className="ad-empty">No user matches.</p>
        ) : (
          <div className="ad-scroll">
            <table className="ad-table usr-table">
              <thead>
                <tr>
                  <th>User</th>
                  <th>Access</th>
                  <th>Last active</th>
                  <th>Searches today</th>
                  <th>AI credits today</th>
                  <th className="is-num">This month</th>
                  <th className="is-num">Recharged</th>
                  <th>Notes</th>
                </tr>
              </thead>
              <tbody>
                {filteredUsers.map((u) => (
                  <tr key={u.id} onClick={() => setSelectedUserId(u.id)}>
                    <td>
                      <button type="button" className="usr-name">
                        {u.name || "Unnamed"}
                      </button>
                      <div className="ad-muted">{u.email}</div>
                    </td>
                    <td>
                      <StatusBadge user={u} />
                      {requestsOf(u).length > 0 && (
                        <div className="usr-asked">Asked for a model</div>
                      )}
                    </td>
                    <td className={isInactive24h(u.last_active_at) ? "ad-muted" : ""}>
                      {formatRelativeTime(u.last_active_at)}
                    </td>
                    <td>
                      <Usage
                        used={u.searches_used}
                        limit={u.search_limit}
                        unlimited={isUserFullAccess(u)}
                      />
                    </td>
                    <td>
                      <Usage
                        used={creditsToday(u)}
                        limit={creditsPerDay(u)}
                        unlimited={noCreditCap(u)}
                      />
                    </td>
                    <td className="is-num">
                      {credits(u.ai_usage?.this_month?.total_tokens ?? 0)}
                      {u.ai_usage?.cost_estimation_enabled && (
                        <div className="ad-muted">
                          ${(u.ai_usage?.this_month?.estimated_cost_usd ?? 0).toFixed(2)}
                        </div>
                      )}
                    </td>
                    <td className="is-num">
                      {(u.topup_credits_remaining ?? 0) > 0 ? (
                        <>
                          {u.topup_credits_remaining!.toLocaleString()}
                          {u.topup_expires_at && (
                            <div className="ad-muted">
                              until {new Date(u.topup_expires_at).toLocaleDateString()}
                            </div>
                          )}
                        </>
                      ) : (
                        <span className="ad-muted">0</span>
                      )}
                    </td>
                    <td className="usr-notes">{u.admin_notes}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>

      {aiSummary && (
        <p className="ad-muted">
          All users together: {formatTokens(aiSummary.today?.total_tokens)} tokens today,{" "}
          {formatTokens(aiSummary.this_month?.total_tokens)} this month,{" "}
          {(aiSummary.lifetime?.llm_calls ?? 0).toLocaleString()} AI calls ever.{" "}
          {!aiSummary.cost_estimation_enabled
            ? "Set AI_COST_PER_1K_* in .env to see dollars."
            : budget
              ? `$${(aiSummary.monthly_remaining_usd ?? 0).toFixed(2)} left of the $${budget.toFixed(2)} monthly budget.`
              : `${formatUsd(aiSummary.this_month?.estimated_cost_usd, true)} this month.`}
        </p>
      )}

      {selectedUser && (
        <UserDetailModal
          user={selectedUser}
          basePath={basePath}
          plans={plans}
          onGive={(purpose) => setGiving({ userId: selectedUser.id, purpose })}
          onDismiss={dismiss}
          onClose={() => setSelectedUserId(null)}
          onChanged={handleChanged}
        />
      )}

      {giving && givingUser && givingModel && (
        <SetRatingModelModal
          key={`${giving.userId}${giving.purpose}`}
          title={`Model for ${givingModel.label.toLowerCase()}`}
          userEmail={givingUser.email}
          current={{
            provider: givingUser[`${givingModel.field}_provider`] || "",
            model: givingUser[`${givingModel.field}_model`] || "",
          }}
          request={givingUser[`${givingModel.field}_model_request`]}
          models={
            { rating: ratingModels, apply_pack: applyPackModels, cv_parsing: cvParsingModels }[
              giving.purpose
            ]
          }
          busy={saving}
          onSubmit={give}
          onCancel={() => setGiving(null)}
        />
      )}

      <details className="ad-more">
        <summary>Maintenance: re-rate saved jobs, delete old jobs</summary>
        <ForceRerateAllPanel />
        <JobCleanupPanel users={users} basePath={basePath} />
      </details>
    </div>
  );
}
