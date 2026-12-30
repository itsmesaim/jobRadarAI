import { Link, useLocation } from "react-router-dom";
import { LogOut, LayoutGrid, Kanban, Settings, Shield, HelpCircle } from "lucide-react";
import { useAuthStore } from "../hooks/useStores";
import { clearUserScopedCache } from "../queryClient";
import { dropDrafts } from "../utils/drafts";
import { Logo } from "./Logo";
import { ThemeToggle } from "./ThemeToggle";
import { NotificationBell } from "./NotificationBell";
import { InstallApp } from "./InstallApp";
import { CvHistoryBell } from "./CvHistoryBell";
import { APP_NAME } from "../config";

interface Props {
  onHelpClick?: () => void;
}

export function Navbar({ onHelpClick }: Props = {}) {
  const location = useLocation();
  const logout = useAuthStore((s) => s.logout);

  const { user } = useAuthStore();
  const links = [
    { to: "/", label: "Jobs", icon: LayoutGrid },
    { to: "/kanban", label: "Applications", icon: Kanban },
    { to: "/settings", label: "Settings", icon: Settings },
  ];

  const bottomNavLinks = links;

  return (
    <>
      <nav className="nav">
        <div
          className="nav-inner"
          style={{
            maxWidth: 1200,
            margin: "0 auto",
            padding: "0 var(--space-5)",
            display: "flex",
            alignItems: "center",
            height: 60,
            minWidth: 0,
          }}
        >
          <Link
            to="/"
            className="nav-brand"
            style={{ textDecoration: "none", marginRight: "var(--space-7)", flexShrink: 0 }}
          >
            <Logo size={28} wordmarkSize={17} />
          </Link>

          <div className="nav-links">
            {links.map(({ to, label, icon: Icon }) => {
              const active = location.pathname === to;
              return (
                <Link key={to} to={to} style={{ textDecoration: "none" }}>
                  <div
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: "var(--space-2)",
                      padding: "var(--space-2) var(--space-4)",
                      borderRadius: "var(--radius-sm)",
                      fontSize: "var(--text-sm)",
                      fontWeight: 500,
                      color: active ? "var(--accent)" : "var(--text-secondary)",
                      background: active ? "var(--accent-light)" : "transparent",
                      transition: "all 0.15s",
                    }}
                  >
                    <Icon size={15} />
                    <span className="nav-label">{label}</span>
                  </div>
                </Link>
              );
            })}
          </div>

          <div
            className="nav-actions"
            style={{
              display: "flex",
              alignItems: "center",
              gap: "var(--space-2)",
              flexShrink: 0,
              marginLeft: "auto",
            }}
          >
            {onHelpClick && (
              <button
                onClick={onHelpClick}
                className="btn btn-ghost"
                style={{ padding: "var(--space-2) var(--space-3)" }}
                title={`How ${APP_NAME} works`}
                aria-label="Help"
              >
                <HelpCircle size={16} />
              </button>
            )}
            <InstallApp />
            <CvHistoryBell />
            <NotificationBell />
            <ThemeToggle />
            <button
              onClick={() => {
                clearUserScopedCache();
                dropDrafts();
                logout();
                window.location.href = "/";
              }}
              className="btn btn-ghost"
              style={{ padding: "var(--space-2) var(--space-3)" }}
              title="Sign out"
            >
              <LogOut size={16} />
            </button>
          </div>
        </div>
      </nav>

      {/* Mobile-only: the top bar's icon links get squeezed out of view with no
        visible scroll affordance on narrow screens, a fixed bottom tab bar
        keeps every destination always visible instead. */}
      <nav className="mobile-bottom-nav" aria-label="Primary">
        {bottomNavLinks.map(({ to, label, icon: Icon }) => {
          const active =
            to === "/"
              ? location.pathname === "/" || location.pathname.startsWith("/jobs/")
              : location.pathname === to;
          return (
            <Link
              key={to}
              to={to}
              className={`mobile-bottom-nav-link${active ? " mobile-bottom-nav-link-active" : ""}`}
            >
              <Icon size={18} />
              <span>{label}</span>
            </Link>
          );
        })}
      </nav>
    </>
  );
}
