import type { ReactNode } from "react";
import { Link } from "react-router-dom";
import { APP_NAME, IS_ADMIN_APP } from "../config";
import { ArrowLeft } from "lucide-react";
import { LogoMark } from "./Logo";
import { AuthStage } from "./AuthStage";
import { ThemeToggle } from "./ThemeToggle";

type AuthPageShellProps = {
  children: ReactNode;
  title?: string;
  subtitle?: string;
  showBrand?: boolean;
};

export function AuthPageShell({ children, title, subtitle, showBrand = true }: AuthPageShellProps) {
  return (
    <div className={`auth-shell${showBrand ? " has-aside" : ""}`}>
      <div className="auth-theme">
        <ThemeToggle />
      </div>

      {!IS_ADMIN_APP && (
        <Link to="/" className="auth-back">
          <ArrowLeft size={16} aria-hidden /> Back to home
        </Link>
      )}

      {showBrand && (
        <aside className="auth-aside">
          <Link to="/" className="auth-brand">
            <LogoMark size={30} />
            {APP_NAME}
          </Link>
          <AuthStage />
        </aside>
      )}

      <div className="auth-main">
        {(title || subtitle) && (
          <div style={{ marginBottom: "var(--space-6)" }}>
            {title && (
              <h1
                style={{
                  fontSize: "var(--text-xl)",
                  fontWeight: 650,
                  margin: "0 0 var(--space-2)",
                  color: "var(--text)",
                }}
              >
                {title}
              </h1>
            )}
            {subtitle && (
              <p style={{ fontSize: "var(--text-sm)", color: "var(--text-muted)", margin: 0 }}>
                {subtitle}
              </p>
            )}
          </div>
        )}

        {children}
      </div>
    </div>
  );
}
