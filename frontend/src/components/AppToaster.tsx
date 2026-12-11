import { Toaster, resolveValue, toast } from "react-hot-toast";
import { AlertTriangle, CheckCircle2, Info, Loader, X } from "lucide-react";

// One toast look for the whole app: left accent bar, line icon, readable text, close button.
export function AppToaster({ top = 72 }: { top?: number }) {
  return (
    <Toaster position="top-center" containerStyle={{ top }} toastOptions={{ duration: 4000 }}>
      {(t) => {
        const kind = t.type === "success" ? "ok" : t.type === "error" ? "bad" : "info";
        return (
          <div
            className={`app-toast is-${kind}${t.visible ? " is-in" : ""}`}
            role={t.type === "error" ? "alert" : "status"}
            style={{ ...t.style }}
          >
            {t.type === "loading" ? (
              <Loader size={18} className="animate-spin" aria-hidden />
            ) : t.type === "success" ? (
              <CheckCircle2 size={18} aria-hidden />
            ) : t.type === "error" ? (
              <AlertTriangle size={18} aria-hidden />
            ) : (
              <Info size={18} aria-hidden />
            )}
            <span className="app-toast-msg">{resolveValue(t.message, t)}</span>
            <button
              type="button"
              className="app-toast-x"
              aria-label="Dismiss"
              onClick={() => toast.dismiss(t.id)}
            >
              <X size={15} />
            </button>
          </div>
        );
      }}
    </Toaster>
  );
}
