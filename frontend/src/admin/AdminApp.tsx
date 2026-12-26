import { useEffect, useState } from "react";
import {
  Activity,
  Bell,
  Cpu,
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
import { AiIssuesPage, EarningsPage, HealthPage, LogsPage } from "./Pages";
import "./admin.css";
import { APP_NAME } from "../config";

const NAV: { id: View; label: string; icon: typeof Users }[] = [
  { id: "overview", label: "Overview", icon: LayoutDashboard },
  { id: "users", label: "Users", icon: Users },
  { id: "models", label: "AI models", icon: Cpu },
  { id: "billing", label: "AI billing", icon: CreditCard },
  { id: "earnings", label: "Earnings", icon: Wallet },
  { id: "ai", label: "AI issues", icon: Sparkles },
  { id: "inbox", label: "Messages", icon: MessageSquare },
  { id: "mail", label: "Mail", icon: Mail },
  { id: "news", label: "Announcements", icon: Bell },
  { id: "health", label: "Health", icon: HeartPulse },
  { id: "jsearch", label: "Job search usage", icon: Search },
  { id: "log", label: "Logs", icon: ScrollText },
];
const TITLE: Record<View, string> = {
  overview: "Overview",
  users: "Users",
  models: "AI models",
  billing: "AI billing",
  earnings: "Earnings and budget",
  ai: "AI issues and routing",
  inbox: "Messages from users",
  mail: "Send email",
  news: "Announcements",
  health: "System health",
  jsearch: "JSearch requests per month",
  log: "Logs and audit",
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
      .then((o) => setUp(o.uptime_seconds))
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
          {NAV.map(({ id, label, icon: Icon }) => (
            <button
              key={id}
              className={`ad-nav ${view === id ? "is-on" : ""}`}
              onClick={() => go(id)}
              aria-current={view === id ? "page" : undefined}
            >
              <Icon size={17} aria-hidden="true" />
              <span>{label}</span>
              {id === "inbox" && open > 0 && <b className="ad-badge">{open}</b>}
            </button>
          ))}
        </nav>
        <div className="ad-side-foot">
          {up != null && (
            <div className="ad-up">
              <span className="ad-led ad-led-sm" aria-hidden="true" />
              Up {fmtUptime(up)}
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
        {view !== "overview" && <h1 className="ad-h1">{TITLE[view]}</h1>}
        {view !== "users" && view !== "models" && !basePath && (
          <p className="ad-empty">Loading...</p>
        )}
        {view === "overview" && !!basePath && <Overview basePath={basePath} go={go} />}
        {(view === "users" || view === "models") && <AdminPage key={view} only={view} />}
        {view === "health" && !!basePath && <HealthPage basePath={basePath} />}
        {view === "jsearch" && !!basePath && <JSearchUsagePage basePath={basePath} />}
        {view === "log" && !!basePath && <LogsPage basePath={basePath} />}
        {view === "earnings" && !!basePath && <EarningsPage basePath={basePath} />}
        {view === "ai" && !!basePath && <AiIssuesPage basePath={basePath} />}
        {!!basePath &&
          (view === "billing" || view === "inbox" || view === "mail" || view === "news") && (
            <div className="ad-page ad-panel">
              <AdminOps basePath={basePath} only={view} />
            </div>
          )}
      </main>
    </div>
  );
}
