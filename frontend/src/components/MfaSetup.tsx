import { useEffect, useState } from "react";
import { toast } from "react-hot-toast";
import { authApi } from "../api/index";
import { useAuthStore } from "../hooks/useStores";
import { APP_NAME } from "../config";

const errText = (e: any, fallback: string) => {
  const d = e?.response?.data?.detail;
  return typeof d === "string" ? d.replace(/^MFA_REQUIRED: /, "") : fallback;
};

/** Recovery codes, shown once. The person must tick "I saved them" before going on. */
export function RecoveryCodes({ codes, onDone }: { codes: string[]; onDone: () => void }) {
  const [saved, setSaved] = useState(false);
  const text = codes.join("\n");
  const download = () => {
    const url = URL.createObjectURL(
      new Blob([`${APP_NAME} recovery codes\n\n${text}\n`], { type: "text/plain" }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = "jobradar-recovery-codes.txt";
    a.click();
    URL.revokeObjectURL(url);
  };
  return (
    <div className="mfa-box">
      <h3>Save your recovery codes</h3>
      <p className="mfa-note">
        If you lose your phone, each of these codes lets you sign in once. We show them only now.
        Keep them somewhere safe, like a password manager.
      </p>
      <div className="mfa-codes" aria-label="Recovery codes">
        {codes.map((c) => (
          <code key={c}>{c}</code>
        ))}
      </div>
      <div className="mfa-row">
        <button
          type="button"
          className="btn btn-secondary"
          onClick={() => navigator.clipboard?.writeText(text).then(() => toast.success("Copied"))}
        >
          Copy
        </button>
        <button type="button" className="btn btn-secondary" onClick={download}>
          Download
        </button>
      </div>
      <label className="mfa-check">
        <input type="checkbox" checked={saved} onChange={(e) => setSaved(e.target.checked)} /> I
        saved them
      </label>
      <button type="button" className="btn btn-primary" disabled={!saved} onClick={onDone}>
        Done
      </button>
    </div>
  );
}

/** Turn on two-step sign-in: scan the QR, type one code, then save the recovery codes. */
export function MfaSetup({ onFinished, intro }: { onFinished: () => void; intro?: string }) {
  const [step, setStep] = useState<"intro" | "scan" | "codes">("intro");
  const [data, setData] = useState<{ secret: string; qr_svg: string } | null>(null);
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const setToken = useAuthStore((s) => s.setToken);

  const start = async () => {
    setBusy(true);
    try {
      setData(await authApi.mfaSetupStart());
      setStep("scan");
    } catch (e) {
      toast.error(errText(e, "Could not start. Try again."));
    } finally {
      setBusy(false);
    }
  };
  const confirm = async () => {
    setBusy(true);
    try {
      const r = await authApi.mfaSetupConfirm(code.trim());
      setToken(r.access_token); // the other sessions were signed out; this one keeps going
      setData(null); // the secret is gone from the page as soon as it is on
      setCodes(r.recovery_codes);
      setStep("codes");
    } catch (e) {
      toast.error(errText(e, "That code did not work."));
    } finally {
      setBusy(false);
    }
  };

  if (step === "codes") return <RecoveryCodes codes={codes} onDone={onFinished} />;
  return (
    <div className="mfa-box">
      {step === "intro" ? (
        <>
          <h3>Turn on two-step sign-in</h3>
          <p className="mfa-note">
            {intro ||
              "After your password, you type a 6-digit code from an authenticator app on your phone. It keeps your account safe even if your password leaks."}
          </p>
          <ol className="mfa-steps">
            <li>
              Install an authenticator app (Google Authenticator, Microsoft Authenticator, Aegis,
              1Password).
            </li>
            <li>Scan the QR code we show you.</li>
            <li>Type the 6-digit code it shows.</li>
          </ol>
          <button type="button" className="btn btn-primary" disabled={busy} onClick={start}>
            {busy ? "Starting..." : "Start"}
          </button>
        </>
      ) : (
        <>
          <h3>Scan this with your authenticator app</h3>
          {data && <div className="mfa-qr" dangerouslySetInnerHTML={{ __html: data.qr_svg }} />}
          <p className="mfa-note">
            Cannot scan? Type this key into the app instead:
            <br />
            <code className="mfa-secret">{data?.secret}</code>
          </p>
          <label className="mfa-field">
            <span>6-digit code from the app</span>
            <input
              className="input"
              inputMode="numeric"
              autoComplete="one-time-code"
              maxLength={6}
              value={code}
              onChange={(e) => setCode(e.target.value.replace(/\D/g, ""))}
              placeholder="123456"
            />
          </label>
          <button
            type="button"
            className="btn btn-primary"
            disabled={busy || code.length !== 6}
            onClick={confirm}
          >
            {busy ? "Checking..." : "Turn on"}
          </button>
        </>
      )}
    </div>
  );
}

/** Settings card: status, turn on, turn off (password and code), new recovery codes. */
export function MfaCard() {
  const user = useAuthStore((s) => s.user);
  const setUser = useAuthStore((s) => s.setUser);
  const setToken = useAuthStore((s) => s.setToken);
  const [st, setSt] = useState<Awaited<ReturnType<typeof authApi.mfaStatus>> | null>(null);
  const [mode, setMode] = useState<"" | "setup" | "off" | "regen" | "codes">("");
  const [pw, setPw] = useState("");
  const [code, setCode] = useState("");
  const [codes, setCodes] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);

  const load = () =>
    authApi
      .mfaStatus()
      .then(setSt)
      .catch(() => setSt(null));
  useEffect(() => {
    void load();
  }, []);
  const refreshMe = async () => {
    try {
      setUser(await authApi.me());
    } catch {
      /* ignore */
    }
    await load();
  };
  const run = async (fn: () => Promise<void>) => {
    setBusy(true);
    try {
      await fn();
    } catch (e) {
      toast.error(errText(e, "That did not work."));
    } finally {
      setBusy(false);
    }
  };

  if (!st) return <p className="mfa-note">Loading...</p>;
  if (!st.available)
    return (
      <p className="mfa-note">
        Two-step sign-in is not available on this server yet. Ask the site owner.
      </p>
    );
  if (mode === "setup")
    return (
      <MfaSetup
        onFinished={() => {
          setMode("");
          void refreshMe();
        }}
      />
    );
  if (mode === "codes")
    return (
      <RecoveryCodes
        codes={codes}
        onDone={() => {
          setMode("");
          setCodes([]);
          void refreshMe();
        }}
      />
    );

  return (
    <div className="mfa-box">
      <div className="mfa-row">
        <strong>{st.enabled ? "On" : "Off"}</strong>
        <span className="mfa-note" style={{ margin: 0 }}>
          {st.enabled
            ? `${st.recovery_left} recovery code${st.recovery_left === 1 ? "" : "s"} left`
            : "Add a code from your phone to your sign-in."}
        </span>
      </div>
      {!st.enabled && (
        <button type="button" className="btn btn-primary" onClick={() => setMode("setup")}>
          Turn on
        </button>
      )}
      {st.enabled && mode === "" && (
        <div className="mfa-row">
          <button type="button" className="btn btn-secondary" onClick={() => setMode("regen")}>
            New recovery codes
          </button>
          {!st.required && !user?.isAdmin && (
            <button type="button" className="btn btn-ghost" onClick={() => setMode("off")}>
              Turn off
            </button>
          )}
        </div>
      )}
      {(mode === "off" || mode === "regen") && (
        <div className="mfa-form">
          <p className="mfa-note">
            {mode === "off"
              ? "To turn it off, enter your password and a current code from your app (or a recovery code)."
              : "Enter a current code from your app. Your old recovery codes stop working."}
          </p>
          {mode === "off" && (
            <label className="mfa-field">
              <span>Password</span>
              <input
                className="input"
                type="password"
                autoComplete="current-password"
                value={pw}
                onChange={(e) => setPw(e.target.value)}
              />
            </label>
          )}
          <label className="mfa-field">
            <span>Code</span>
            <input
              className="input"
              inputMode="numeric"
              autoComplete="one-time-code"
              value={code}
              onChange={(e) => setCode(e.target.value)}
              placeholder="123456"
            />
          </label>
          <div className="mfa-row">
            <button
              type="button"
              className="btn btn-primary"
              disabled={busy || !code.trim() || (mode === "off" && !pw)}
              onClick={() =>
                run(async () => {
                  if (mode === "off") {
                    const r = await authApi.mfaDisable(pw, code.trim());
                    setToken(r.access_token);
                    toast.success("Two-step sign-in is off.");
                    setMode("");
                    await refreshMe();
                  } else {
                    const r = await authApi.mfaRegenerate(code.trim());
                    setCodes(r.recovery_codes);
                    setMode("codes");
                  }
                  setPw("");
                  setCode("");
                })
              }
            >
              {mode === "off" ? "Turn off" : "Make new codes"}
            </button>
            <button
              type="button"
              className="btn btn-ghost"
              onClick={() => {
                setMode("");
                setPw("");
                setCode("");
              }}
            >
              Cancel
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

/** Full-page version for an admin who has not set MFA up yet: nothing else is reachable. */
export function MfaRequiredPage({ onDone }: { onDone: () => void }) {
  return (
    <div className="mfa-page">
      <MfaSetup
        intro="Admin accounts must use two-step sign-in. Set it up now to continue. Until then, nothing else in the admin area works."
        onFinished={onDone}
      />
    </div>
  );
}
