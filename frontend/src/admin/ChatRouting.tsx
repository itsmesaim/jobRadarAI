import { useEffect, useState } from "react";
import { toast } from "react-hot-toast";
import { adminApi } from "../api";
import type { ModelRow } from "../utils/modelRows";
import { providerName } from "./names";

/** Which stronger model answers hard job chat questions, one per provider. */
export function ChatRouting({ basePath, models }: { basePath: string; models: ModelRow[] }) {
  const [enabled, setEnabled] = useState(false);
  const [strong, setStrong] = useState<Record<string, string>>({});
  useEffect(() => {
    adminApi
      .chatRouting(basePath)
      .then((c) => {
        setEnabled(!!c.enabled);
        setStrong(c.strong || {});
      })
      .catch(() => {});
  }, [basePath]);
  const providers = [...new Set([...models.map((m) => m.provider), ...Object.keys(strong)])].sort();
  const save = async () => {
    try {
      const picked = Object.entries(strong).filter(([, model]) => model);
      const c = await adminApi.saveChatRouting(basePath, {
        enabled,
        strong: Object.fromEntries(picked),
      });
      setStrong(c.strong || {});
      toast.success("Saved");
    } catch (e: any) {
      const detail = e?.response?.data?.detail;
      toast.error(typeof detail === "string" ? detail : "Could not save");
    }
  };
  return (
    <section className="ad-panel">
      <header className="ad-panel-h">
        <h2>Hard chat questions</h2>
        <label className="ad-switch">
          <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
          Stronger model
        </label>
      </header>
      <p className="ad-muted ad-lead">
        Long questions, comparisons and negotiation go to the model you pick here. The chat never
        moves a user to another provider.
      </p>
      {enabled && (
        <div className="mdl-route">
          {providers.map((p) => {
            const names = models.filter((m) => m.provider === p).map((m) => m.model);
            if (strong[p] && !names.includes(strong[p])) names.push(strong[p]);
            return (
              <label key={p} className="ops-field">
                <span>{providerName(p)}</span>
                <select
                  className="input"
                  value={strong[p] || ""}
                  onChange={(e) => setStrong({ ...strong, [p]: e.target.value })}
                >
                  <option value="">Same model</option>
                  {names.map((n) => (
                    <option key={n}>{n}</option>
                  ))}
                </select>
              </label>
            );
          })}
        </div>
      )}
      <div className="ops-actions" style={{ marginTop: 14 }}>
        <button className="btn btn-primary" onClick={save}>
          Save
        </button>
      </div>
    </section>
  );
}
