import { useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import toast from "react-hot-toast";
import { authApi } from "../api/index";
import { AuthPageShell } from "../components/AuthPageShell";
import { useAuthStore } from "../hooks/useStores";
import { clearUserScopedCache } from "../queryClient";
import { dropDrafts } from "../utils/drafts";
import { safeNextPath } from "../utils/safeRedirect";
import { IS_ADMIN_APP } from "../config";

export function LoginPage() {
  const [mode, setMode] = useState<"login" | "register">(() =>
    !IS_ADMIN_APP && new URLSearchParams(window.location.search).get("mode") === "register"
      ? "register"
      : "login",
  );
  const [form, setForm] = useState({ name: "", email: "", password: "" });
  const [agreedToTerms, setAgreedToTerms] = useState(false);
  const [loading, setLoading] = useState(false);
  const [mfaToken, setMfaToken] = useState<string | null>(null);
  const [mfaCode, setMfaCode] = useState("");
  const [errors, setErrors] = useState<Record<string, string>>({});
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const setToken = useAuthStore((s) => s.setToken);

  const validate = () => {
    const e: Record<string, string> = {};
    if (mode === "register" && !form.name.trim()) e.name = "Name is required";
    if (!form.email.trim()) e.email = "Email is required";
    else if (!/\S+@\S+\.\S+/.test(form.email)) e.email = "Enter a valid email";
    if (!form.password) e.password = "Password is required";
    else if (form.password.length < 8) e.password = "At least 8 characters";
    if (mode === "register" && !agreedToTerms) {
      e.terms = "You must agree to the Privacy Policy and Terms of Service";
    }
    setErrors(e);
    return Object.keys(e).length === 0;
  };

  const finishLogin = async (accessToken: string, firstTime = false) => {
    clearUserScopedCache();
    setToken(accessToken);
    try {
      const me = await authApi.me();
      useAuthStore.getState().setUser(me);
      dropDrafts(me.id);
    } catch {}
    // Back to the page that sent them here (e.g. a job link in an email).
    navigate(firstTime ? "/welcome" : safeNextPath(searchParams.get("next")), { replace: true });
  };

  const submitCode = async () => {
    if (!mfaToken || !mfaCode.trim()) return;
    setLoading(true);
    try {
      const data = await authApi.mfaVerify(mfaToken, mfaCode.trim());
      await finishLogin(data.access_token);
    } catch (err: any) {
      const status = err.response?.status;
      toast.error(err.response?.data?.detail || "Something went wrong");
      if (status === 401 && !err.response?.data?.detail) setMfaToken(null);
    } finally {
      setLoading(false);
    }
  };

  const handleSubmit = async () => {
    if (!validate()) return;
    setLoading(true);
    try {
      let data: { access_token: string; mfa_required?: boolean; mfa_token?: string | null };
      if (mode === "login") {
        data = await authApi.login(form.email, form.password);
      } else {
        data = await authApi.register(form.name, form.email, form.password);
      }
      if (data.mfa_required && data.mfa_token) {
        setMfaToken(data.mfa_token); // password was right: now ask for the code
        return;
      }
      await finishLogin(data.access_token, mode === "register");
    } catch (err: any) {
      toast.error(err.response?.data?.detail || "Something went wrong");
    } finally {
      setLoading(false);
    }
  };

  if (mfaToken) {
    return (
      <AuthPageShell>
        <div className="card" style={{ padding: "var(--space-6)" }}>
          <h2 style={{ margin: "0 0 var(--space-2)", fontSize: "var(--text-lg)" }}>
            Enter your code
          </h2>
          <p
            style={{
              margin: "0 0 var(--space-4)",
              color: "var(--text-secondary)",
              fontSize: "var(--text-sm)",
            }}
          >
            Open your authenticator app and type the 6-digit code. Lost your phone? Type one of your
            recovery codes instead.
          </p>
          <input
            className="input"
            autoFocus
            inputMode="text"
            autoComplete="one-time-code"
            placeholder="123456"
            value={mfaCode}
            onChange={(e) => setMfaCode(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && void submitCode()}
            aria-label="Code"
            style={{ fontSize: 20, letterSpacing: "0.12em", marginBottom: "var(--space-4)" }}
          />
          <button
            className="btn btn-primary"
            style={{ width: "100%" }}
            disabled={loading || !mfaCode.trim()}
            onClick={() => void submitCode()}
          >
            {loading ? "Checking..." : "Sign in"}
          </button>
          <button
            className="btn btn-ghost"
            style={{ width: "100%", marginTop: "var(--space-2)" }}
            onClick={() => {
              setMfaToken(null);
              setMfaCode("");
            }}
          >
            Back
          </button>
        </div>
      </AuthPageShell>
    );
  }

  return (
    <AuthPageShell>
      <div className="card" style={{ padding: "var(--space-6)" }}>
        {searchParams.get("reason") === "expired" && (
          <p role="status" style={{ margin: "0 0 var(--space-4)", fontSize: "var(--text-sm)" }}>
            Your session ended. Sign in again.
          </p>
        )}
        {/* Mode toggle: the admin site has no sign-up */}
        <div
          style={{
            display: IS_ADMIN_APP ? "none" : "flex",
            background: "var(--bg-secondary)",
            borderRadius: "var(--radius)",
            padding: "var(--space-1)",
            marginBottom: "var(--space-6)",
          }}
        >
          {(["login", "register"] as const).map((m) => (
            <button
              key={m}
              onClick={() => {
                setMode(m);
                setErrors({});
              }}
              style={{
                flex: 1,
                padding: "var(--space-2) var(--space-3)",
                borderRadius: "var(--radius-sm)",
                fontSize: "var(--text-sm)",
                fontWeight: 500,
                border: "none",
                cursor: "pointer",
                background: mode === m ? "var(--bg-card)" : "transparent",
                color: mode === m ? "var(--text)" : "var(--text-muted)",
                boxShadow: mode === m ? "var(--shadow)" : "none",
                textTransform: "capitalize",
                transition: "all 0.15s",
              }}
            >
              {m === "login" ? "Sign in" : "Create account"}
            </button>
          ))}
        </div>

        <div style={{ display: "flex", flexDirection: "column", gap: "var(--space-4)" }}>
          {mode === "register" && (
            <div>
              <label className="label">Full name</label>
              <input
                className="input"
                placeholder="Your name"
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                style={errors.name ? { borderColor: "var(--danger)" } : {}}
              />
              {errors.name && (
                <p
                  style={{
                    fontSize: "var(--text-xs)",
                    color: "var(--danger)",
                    marginTop: "var(--space-1)",
                  }}
                >
                  {errors.name}
                </p>
              )}
            </div>
          )}

          <div>
            <label className="label">Email</label>
            <input
              className="input"
              type="email"
              placeholder="you@example.com"
              value={form.email}
              onChange={(e) => setForm({ ...form, email: e.target.value })}
              style={errors.email ? { borderColor: "var(--danger)" } : {}}
            />
            {errors.email && (
              <p
                style={{
                  fontSize: "var(--text-xs)",
                  color: "var(--danger)",
                  marginTop: "var(--space-1)",
                }}
              >
                {errors.email}
              </p>
            )}
          </div>

          <div>
            <label className="label">Password</label>
            <input
              className="input"
              type="password"
              placeholder={mode === "register" ? "Min. 8 characters" : "Your password"}
              value={form.password}
              onChange={(e) => setForm({ ...form, password: e.target.value })}
              onKeyDown={(e) => e.key === "Enter" && handleSubmit()}
              style={errors.password ? { borderColor: "var(--danger)" } : {}}
            />
            {errors.password && (
              <p
                style={{
                  fontSize: "var(--text-xs)",
                  color: "var(--danger)",
                  marginTop: "var(--space-1)",
                }}
              >
                {errors.password}
              </p>
            )}
            {mode === "login" && !IS_ADMIN_APP && (
              <p
                style={{
                  margin: "var(--space-2) 0 0",
                  fontSize: "var(--text-xs)",
                  textAlign: "right",
                }}
              >
                <Link to="/forgot-password" style={{ color: "var(--accent)" }}>
                  Forgot password?
                </Link>
              </p>
            )}
          </div>

          {mode === "register" && (
            <div>
              <label
                style={{
                  display: "flex",
                  alignItems: "flex-start",
                  gap: "var(--space-2)",
                  fontSize: "var(--text-xs)",
                  color: "var(--text-secondary)",
                  cursor: "pointer",
                }}
              >
                <input
                  type="checkbox"
                  checked={agreedToTerms}
                  onChange={(e) => setAgreedToTerms(e.target.checked)}
                  style={{ marginTop: 2 }}
                />
                <span>
                  I agree to the{" "}
                  <Link to="/privacy" target="_blank" style={{ color: "var(--accent)" }}>
                    Privacy Policy
                  </Link>{" "}
                  and{" "}
                  <Link to="/terms" target="_blank" style={{ color: "var(--accent)" }}>
                    Terms of Service
                  </Link>
                </span>
              </label>
              {errors.terms && (
                <p
                  style={{
                    fontSize: "var(--text-xs)",
                    color: "var(--danger)",
                    marginTop: "var(--space-1)",
                  }}
                >
                  {errors.terms}
                </p>
              )}
            </div>
          )}

          <button
            onClick={handleSubmit}
            disabled={loading}
            className="btn btn-primary"
            style={{
              width: "100%",
              justifyContent: "center",
              padding: "var(--space-3)",
              marginTop: "var(--space-1)",
            }}
          >
            {loading ? "Please wait..." : mode === "login" ? "Sign in" : "Create account"}
          </button>
        </div>
      </div>
    </AuthPageShell>
  );
}
