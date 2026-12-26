import { useEffect, useState } from "react";
import { Download, Share } from "lucide-react";

/** Chrome and Edge fire this when the app can be installed. It is not in the TypeScript DOM types. */
interface InstallPromptEvent extends Event {
  prompt: () => Promise<void>;
  userChoice: Promise<{ outcome: "accepted" | "dismissed" }>;
}

const isStandalone = () =>
  window.matchMedia?.("(display-mode: standalone)").matches ||
  (navigator as Navigator & { standalone?: boolean }).standalone === true;

/** iPhone and iPad Safari never offer an install prompt: the only way is Share, Add to Home Screen. */
export const isIos = (
  ua: string = navigator.userAgent,
  touchPoints: number = navigator.maxTouchPoints,
) => /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && touchPoints > 1); // iPadOS reports as a Mac

/** The install button. Shows only when the browser says the app can be installed (never in the
 *  installed app itself). On iPhone it shows a short hint instead, since Safari has no prompt. */
export function InstallApp() {
  const [event, setEvent] = useState<InstallPromptEvent | null>(null);
  const [hint, setHint] = useState(false);
  const [installed, setInstalled] = useState(false);
  const ios = isIos();

  useEffect(() => {
    const onPrompt = (e: Event) => {
      e.preventDefault(); // keep the browser's own mini bar away; our button asks instead
      setEvent(e as InstallPromptEvent);
    };
    const onInstalled = () => {
      setEvent(null);
      setInstalled(true);
    };
    window.addEventListener("beforeinstallprompt", onPrompt);
    window.addEventListener("appinstalled", onInstalled);
    return () => {
      window.removeEventListener("beforeinstallprompt", onPrompt);
      window.removeEventListener("appinstalled", onInstalled);
    };
  }, []);

  if (installed || isStandalone()) return null;

  if (event)
    return (
      <button
        type="button"
        className="btn btn-ghost"
        style={{ padding: "var(--space-2) var(--space-3)" }}
        title="Install app"
        onClick={async () => {
          await event.prompt();
          await event.userChoice; // one prompt per event: it is spent whatever the answer
          setEvent(null);
        }}
      >
        <Download size={16} /> <span className="nav-label">Install app</span>
      </button>
    );

  if (ios)
    return (
      <span style={{ position: "relative" }}>
        <button
          type="button"
          className="btn btn-ghost"
          style={{ padding: "var(--space-2) var(--space-3)" }}
          aria-expanded={hint}
          onClick={() => setHint((v) => !v)}
        >
          <Download size={16} /> <span className="nav-label">Install app</span>
        </button>
        {hint && (
          <p role="status" className="install-hint">
            Tap <Share size={13} aria-label="Share" /> then <strong>Add to Home Screen</strong>.
          </p>
        )}
      </span>
    );

  return null;
}
