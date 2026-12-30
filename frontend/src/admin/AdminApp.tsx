import { useEffect, useState } from "react";
import {
  Activity,
  Bell,
  Cpu,
  Gift,
  CreditCard,
  HeartPulse,
  LayoutDashboard,
  Mail,
  MessageSquare,
  ScrollText,
  Search,
  Sparkles,
  Users,
  LogOut,
  Wallet,
} from "lucide-react";
import { AdminPage } from "../pages/Admin";
import { AdminOps } from "../components/AdminOps";
import { useAuthStore } from "../hooks/useStores";
import { adminApi, authApi } from "../api";
import { MfaRequiredPage } from "../components/MfaSetup";
import { Overview, fmtUptime, type View } from "./Overview";
import { JSearchUsagePage } from "./JSearchUsage";
import { when } from "./names";
import { AiIssuesPage } from "./AiIssues";
import { LogsPage } from "./LogsPage";
import { PlansPage } from "./PlansPage";
import { EarningsPage, HealthPage } from "./Pages";
import "./admin.css";
import { APP_NAME } from "../config";

type NavItem = { id: View; label: string; icon: typeof Users };
const GROUPS: { label?: string; items: NavItem[] }[] = [
  { items: [{ id: "overview", label: "Overview", icon: LayoutDashboard }] },
  {
    label: "People",
    items: [
      { id: "users", label: "Users", icon: Users },
      { id: "inbox", label: "Messages", icon: MessageSquare },
      { id: "mail", label: "Mail", icon: Mail },
      { id: "news", label: "Announcements", icon: Bell },
    ],
  },
  {
    label: "AI and money",
    items: [
      { id: "plans", label: "Plans and offers", icon: Gift },
      { id: "models", label: "AI models", icon: Cpu },
      { id: "billing", label: "AI billing", icon: CreditCard },
      { id: "earnings", label: "Earnings", icon: Wallet },
      { id: "ai", label: "AI issues", icon: Sparkles },
    ],
  },
  {
    label: "System",
    items: [
      { id: "health", label: "Health", icon: HeartPulse },
      { id: "jsearch", label: "Job search usage", icon: Search },
      { id: "log", label: "Logs", icon: ScrollText },
    ],
  },
];
const NAV = GROUPS.flatMap((g) => g.items);
const TITLE: Record<View, [title: string, about: string]> = {
  overview: ["Overview", ""],
  users: ["Users", "Who has an account, what they used today, and what they may use."],
  plans: ["Plans and offers", "How many credits people get, and what you give on top."],
  models: ["AI models", "Which model does which job, and what it costs."],
  billing: ["AI billing", "What you paid the AI providers, what is left, and what you charge."],
  earnings: ["Earnings", "What users paid you, and what is left after costs."],
  ai: ["AI issues", "Why AI calls failed, for whom, and which model to change."],
  inbox: ["Messages", "What users wrote to you. Replies go out by email."],
  mail: ["Mail", "Write to one user or to everyone."],
  news: ["Announcements", "The bar users see at the top of the app."],
  health: ["Health", "Checked every 20 seconds."],
  jsearch: ["Job search usage", "JSearch requests this month, limits and the request log."],
  log: ["Logs", "Admin actions, emails, failed searches and source alerts in one list."],
};

function readView(): View {
  const h = window.location.hash.replace("#", "") as View;
  return NAV.some((n) => n.id === h) ? h : "overview";
}

export function AdminApp() {
  const { user, logout } = useAuthStore();
  const basePath = user?.adminBasePath || "";
  const [view, setView] = useState<View>(readView);
  const [open, setOpen] = useState(0);
  const [commit, setCommit] = useState<{ hash: string; subject: string; at: string } | null>(null);
  const [up, setUp] = useState<number | null>(null);

  const go = (v: View) => {
    window.location.hash = v;
    setView(v);
  };
  useEffect(() => {
    const on = () => setView(readView());
    window.addEventListener("hashchange", on);
    return () => window.removeEventListener("hashchange", on);
  }, []);
  useEffect(() => {
    if (!basePath) return;
    const tick = () =>
      adminApi
        .inbox(basePath, "open")
        .then((r) => setOpen(r.open_count))
        .catch(() => {});
    tick();
    adminApi
      .overview(basePath)
      .then((o) => {
        setUp(o.uptime_seconds);
        setCommit(o.commit);
      })
      .catch(() => {});
    const t = setInterval(tick, 60000);
    return () => clearInterval(t);
  }, [basePath, view]);

  if (user && !user.isAdmin)
    return <div className="ad-denied">Access denied. This account is not an admin.</div>;
  // An admin must have two-step sign-in. Until it is on, this is the only page.
  if (user && user.isAdmin && !user.mfaEnabled)
    return (
      <MfaRequiredPage
        onDone={() =>
          authApi
            .me()
            .then((u) => useAuthStore.getState().setUser(u))
            .catch(() => {})
        }
      />
    );

  return (
    <div className="ad-app">
      <aside className="ad-side">
        <div className="ad-brand">
          <span className="ad-brand-mark">
            <Activity size={18} aria-hidden="true" />
          </span>
          <div>
            <strong>{APP_NAME}</strong>
            <small>Admin console</small>
          </div>
        </div>
        <nav aria-label="Admin sections">
          {GROUPS.map((g, i) => (
            <div key={i} className="ad-nav-group" role="group" aria-label={g.label}>
              {g.label && <span className="ad-nav-label">{g.label}</span>}
              {g.items.map(({ id, label, icon: Icon }) => (
                <button
                  key={id}
                  className={`ad-nav ${view === id ? "is-on" : ""}`}
                  onClick={() => go(id)}
                  aria-current={view === id ? "page" : undefined}
                >
                  <Icon size={16} aria-hidden="true" />
                  <span>{label}</span>
                  {id === "inbox" && open > 0 && <b className="ad-badge">{open}</b>}
                </button>
              ))}
            </div>
          ))}
        </nav>
        <div className="ad-side-foot">
          {up != null && (
            <div className="ad-up">
              <span className="ad-led ad-led-sm" aria-hidden="true" />
              Up {fmtUptime(up)}
            </div>
          )}
          {commit && (
            <div className="ad-commit-now" title={`${commit.subject} (${when(commit.at)})`}>
              Running <code>{commit.hash}</code>
              <span>{commit.subject}</span>
            </div>
          )}
          <div className="ad-who">{user?.email}</div>
          <button className="ad-nav" onClick={logout}>
            <LogOut size={16} aria-hidden="true" />
            <span>Log out</span>
          </button>
        </div>
      </aside>

      <main className="ad-main">
        {view !== "overview" && (
          <header className="ad-top">
            <h1>{TITLE[view][0]}</h1>
            <p>{TITLE[view][1]}</p>
          </header>
        )}
        {view !== "users" && view !== "models" && !basePath && (
          <p className="ad-empty">Loading...</p>
        )}
        {view === "overview" && !!basePath && <Overview basePath={basePath} go={go} />}
        {(view === "users" || view === "models") && <AdminPage key={view} only={view} />}
        {view === "health" && !!basePath && <HealthPage basePath={basePath} />}
        {view === "jsearch" && !!basePath && <JSearchUsagePage basePath={basePath} />}
        {view === "plans" && !!basePath && <PlansPage basePath={basePath} />}
        {view === "log" && !!basePath && <LogsPage basePath={basePath} />}
        {view === "earnings" && !!basePath && <EarningsPage basePath={basePath} />}
        {view === "ai" && !!basePath && <AiIssuesPage basePath={basePath} />}
        {!!basePath &&
          (view === "billing" || view === "inbox" || view === "mail" || view === "news") && (
            <div className="ad-page">
              <AdminOps basePath={basePath} only={view} />
            </div>
          )}
      </main>
    </div>
  );
}
