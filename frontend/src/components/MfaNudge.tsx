import { useState } from "react";
import { Link } from "react-router-dom";
import { ShieldCheck, X } from "lucide-react";
import { useAuthStore } from "../hooks/useStores";

const keyFor = (id: string) => `mfa_nudge_dismissed_${id}`;

/** One dismissible line asking a signed-in user to turn on two-step sign-in. Admins are forced to
 *  set it up elsewhere, and users who already have it never see this. */
export function MfaNudge() {
  const user = useAuthStore((s) => s.user);
  const [gone, setGone] = useState(false);
  if (!user || user.isAdmin || user.mfaEnabled || gone) return null;
  if (localStorage.getItem(keyFor(user.id))) return null;
  const dismiss = () => {
    localStorage.setItem(keyFor(user.id), "1");
    setGone(true);
  };
  return (
    <div className="mfa-nudge" role="status">
      <ShieldCheck size={16} aria-hidden />
      <span>
        Add a second step to your sign-in. It takes a minute with an authenticator app.{" "}
        <Link to="/settings?section=account" onClick={dismiss}>
          Turn it on
        </Link>
      </span>
      <button type="button" onClick={dismiss} aria-label="Dismiss">
        <X size={16} aria-hidden />
      </button>
    </div>
  );
}
