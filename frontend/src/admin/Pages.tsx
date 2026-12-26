import { useCallback, useEffect, useState } from "react";
import { toast } from "react-hot-toast";
import { Download } from "lucide-react";
import { adminApi } from "../api";
import { providerName } from "./names";

const SOURCE: Record<string, string> = {
  jooble: "Jooble",
  indeed: "Indeed",
  jsearch: "JSearch",
  ats: "Career boards",
};
const PROBLEM: Record<string, string> = {
  quota: "out of quota",
  rate_limit: "rate limited",
  auth: "key rejected",
  network: "not responding",
  missing_key: "not connected yet, add its API key on the server",
};
const OPERATION: Record<string, string> = {
  chat: "Job chat",
  cv_upload: "CV upload",
  apply_pack: "CV and cover letter",
  rating: "Job rating",
};
const when = (iso?: string) => (iso ? new Date(iso).toLocaleString() : "never");
const errText = (e: any) =>
  typeof e?.response?.data?.detail === "string" ? e.response.data.detail : "Something went wrong";

function Led({ state }: { state: "ok" | "warn" | "bad" | "off" }) {
  const color = {
    ok: "var(--accent)",
    warn: "var(--warning)",
    bad: "var(--danger, #c0392b)",
    off: "var(--text-muted)",
  }[state];
  return <span className="ad-dot" style={{ background: color }} aria-hidden="true" />;
}

function Line({
  state,
  label,
  value,
}: {
  state: "ok" | "warn" | "bad" | "off";
  label: string;
  value?: string;
}) {
  return (
    <div className="ad-line">
      <Led state={state} />
      <span>{label}</span>
      <span className="ad-muted ad-line-v">{value}</span>
    </div>
  );
}

/* ---------- Health ---------- */
export function HealthPage({ basePath }: { basePath: string }) {
  const [h, setH] = useState<any>(null);
  const load = useCallback(
    () =>
      adminApi
        .healthReport(basePath)
        .then(setH)
        .catch(() => toast.error("Could not load health")),
    [basePath],
  );
  useEffect(() => {
    load();
    const t = setInterval(load, 20000);
    return () => clearInterval(t);
  }, [load]);
  if (!h) return <p className="ad-empty">Loading...</p>;
  const verdict =
    h.overall === "ok"
      ? "Everything works"
      : h.overall === "warn"
        ? "Needs attention"
        : "Something is down";
  return (
    <div className="ad-stack">
      <section className={`ad-pulse ad-pulse-${h.overall}`}>
        <span className="ad-led" aria-hidden="true" />
        <div>
          <h2 className="ad-pulse-title">{verdict}</h2>
          <p className="ad-pulse-sub">Checked just now. This page refreshes every 20 seconds.</p>
        </div>
        <button className="ad-btn" onClick={load}>
          Check again
        </button>
      </section>
      <div className="ad-grid3">
        <section className="ad-panel">
          <header className="ad-panel-h">
            <h2>Core</h2>
          </header>
          <Line
            state={h.database.ok ? "ok" : "bad"}
            label="Database"
            value={h.database.ok ? `${h.database.ms} ms` : "Not reachable"}
          />
          <Line
            state={h.scheduler.running ? "ok" : "bad"}
            label="Background jobs"
            value={h.scheduler.running ? "Running" : "Stopped"}
          />
          <Line
            state={h.scheduler.last_cycle_finished ? "ok" : "off"}
            label="Last auto search"
            value={when(h.scheduler.last_cycle_finished)}
          />
          <Line
            state={h.smtp ? "ok" : "warn"}
            label="Email sending"
            value={h.smtp ? "Set up" : "Not set up"}
          />
        </section>
        <section className="ad-panel">
          <header className="ad-panel-h">
            <h2>AI providers</h2>
            <span>API keys</span>
          </header>
          {Object.entries(h.providers).map(([k, v]) => (
            <Line
              key={k}
              state={v ? "ok" : "off"}
              label={providerName(k)}
              value={v ? "Key set" : "No key"}
            />
          ))}
        </section>
        <section className="ad-panel">
          <header className="ad-panel-h">
            <h2>Job sources</h2>
          </header>
          {Object.entries(h.job_sources).map(([k, v]) => (
            <Line
              key={k}
              state={v ? "ok" : "warn"}
              label={SOURCE[k] || k}
              value={v ? "Connected" : "Not connected, add its API key on the server"}
            />
          ))}
          {h.jsearch_usage && (
            <Line
              state={
                !h.jsearch_usage.key_set
                  ? "off"
                  : h.jsearch_usage.free_left <= 0
                    ? "bad"
                    : h.jsearch_usage.warning
                      ? "warn"
                      : "ok"
              }
              label="JSearch requests this month"
              value={
                h.jsearch_usage.key_set
                  ? `${h.jsearch_usage.requests_used} of ${h.jsearch_usage.free_cap}`
                  : "Key not set"
              }
            />
          )}
          <Line
            state={h.crawl_failures_24h ? "warn" : "ok"}
            label="Failed searches, 24h"
            value={String(h.crawl_failures_24h)}
          />
          <Line
            state="ok"
            label="Search cache"
            value={`${h.search_cache.hits} reused, ${h.search_cache.misses} fetched`}
          />
        </section>
      </div>
      <section className="ad-panel">
        <header className="ad-panel-h">
          <h2>AI balances</h2>
        </header>
        {h.billing.length === 0 && <p className="ad-empty">No AI usage recorded yet.</p>}
        {h.billing.map((b: any) => (
          <Line
            key={b.provider}
            state={
              b.status === "ok"
                ? "ok"
                : b.status === "untracked"
                  ? "off"
                  : b.status === "low"
                    ? "warn"
                    : "bad"
            }
            label={providerName(b.provider)}
            value={
              b.remaining_usd == null
                ? "No payment recorded"
                : `$${b.remaining_usd.toFixed(2)} left (${b.status})`
            }
          />
        ))}
      </section>
    </div>
  );
}

/* ---------- Logs ---------- */
const EXPORTS: [string, string][] = [
  ["ai_events", "AI problems and routing"],
  ["ai_spend", "AI usage and cost per day"],
  ["audit", "Admin actions"],
  ["mail", "Email sent"],
  ["inbox", "User messages"],
  ["users", "Users overview"],
];

export function LogsPage({ basePath }: { basePath: string }) {
  const [log, setLog] = useState<any>(null);
  const [mail, setMail] = useState<any[]>([]);
  useEffect(() => {
    adminApi
      .systemLog(basePath)
      .then(setLog)
      .catch(() => toast.error("Could not load logs"));
    adminApi
      .mailLog(basePath)
      .then((r) => setMail(r.mail))
      .catch(() => {});
  }, [basePath]);
  const get = async (name: string, format: "csv" | "json") => {
    try {
      await adminApi.downloadExport(basePath, name, format);
    } catch (e) {
      toast.error(errText(e));
    }
  };
  if (!log) return <p className="ad-empty">Loading...</p>;
  return (
    <div className="ad-stack">
      <section className="ad-panel">
        <header className="ad-panel-h">
          <h2>Download data</h2>
          <span>Opens in Excel or Sheets</span>
        </header>
        <div className="ad-exports">
          {EXPORTS.map(([name, label]) => (
            <div key={name} className="ad-export">
              <span>{label}</span>
              <span>
                <button className="ad-btn ad-btn-sm" onClick={() => get(name, "csv")}>
                  <Download size={13} aria-hidden="true" /> CSV
                </button>
                <button className="ad-btn ad-btn-sm" onClick={() => get(name, "json")}>
                  JSON
                </button>
              </span>
            </div>
          ))}
        </div>
      </section>
      <div className="ad-grid2">
        <section className="ad-panel">
          <header className="ad-panel-h">
            <h2>Job source alerts</h2>
          </header>
          {log.source_alerts.length === 0 && <p className="ad-empty">No alerts.</p>}
          {log.source_alerts.map((a: any, i: number) => (
            <Line
              key={i}
              state="warn"
              label={`${SOURCE[a.source] || a.source} ${PROBLEM[a.kind] || a.kind}`}
              value={a.day}
            />
          ))}
          <header className="ad-panel-h ad-panel-h2">
            <h2>Users whose last search had a problem</h2>
          </header>
          {log.failed_crawls.length === 0 && <p className="ad-empty">None.</p>}
          {log.failed_crawls.map((f: any, i: number) => (
            <div key={i} className="ad-row">
              <span>{f.email}</span>
              <span className="ad-muted">
                {f.errors
                  .map((e: any) => `${SOURCE[e.source] || e.source} ${PROBLEM[e.kind] || e.kind}`)
                  .join(", ")}
              </span>
            </div>
          ))}
        </section>
        <section className="ad-panel">
          <header className="ad-panel-h">
            <h2>Admin actions</h2>
          </header>
          {log.audit.length === 0 && <p className="ad-empty">Nothing yet.</p>}
          <ol className="ad-timeline">
            {log.audit.map((a: any, i: number) => (
              <li key={i}>
                <span className="ad-muted">{when(a.at)}</span>
                <span>{a.detail}</span>
              </li>
            ))}
          </ol>
          <header className="ad-panel-h ad-panel-h2">
            <h2>Emails sent</h2>
          </header>
          {mail.length === 0 && <p className="ad-empty">None.</p>}
          {mail.slice(0, 8).map((m, i) => (
            <div key={i} className="ad-row">
              <span>{m.subject}</span>
              <span className="ad-muted">
                {m.recipients} people, {when(m.at)}
              </span>
            </div>
          ))}
        </section>
      </div>
    </div>
  );
}

/* ---------- AI issues ---------- */
function ChatRouting({ basePath }: { basePath: string }) {
  const [enabled, setEnabled] = useState(false);
  const [rows, setRows] = useState<{ provider: string; model: string }[]>([]);
  useEffect(() => {
    adminApi
      .chatRouting(basePath)
      .then((c) => {
        setEnabled(c.enabled);
        setRows(Object.entries(c.strong).map(([provider, model]) => ({ provider, model })));
      })
      .catch(() => {});
  }, [basePath]);
  const save = async () => {
    try {
      const c = await adminApi.saveChatRouting(basePath, {
        enabled,
        strong: Object.fromEntries(
          rows
            .filter((r) => r.provider.trim() && r.model.trim())
            .map((r) => [r.provider.trim(), r.model.trim()]),
        ),
      });
      setRows(Object.entries(c.strong).map(([provider, model]) => ({ provider, model })));
      toast.success("Chat routing saved");
    } catch (e) {
      toast.error(errText(e));
    }
  };
  return (
    <section className="ad-panel">
      <header className="ad-panel-h">
        <h2>Hard questions in job chat</h2>
      </header>
      <p className="ad-muted ad-lead">
        When a question looks hard (long, several questions, or asks for negotiation, comparisons, a
        career plan), the chat answers with a stronger model. It always stays with the provider the
        user already uses, so their data never goes to another company. Every switch is recorded
        below.
      </p>
      <label className="ad-switch">
        <input type="checkbox" checked={enabled} onChange={(e) => setEnabled(e.target.checked)} />
        <span>{enabled ? "On" : "Off"}</span>
      </label>
      {rows.map((r, i) => (
        <div key={i} className="ad-formrow">
          <input
            className="input"
            value={r.provider}
            placeholder="Provider, e.g. openai"
            aria-label="Provider"
            onChange={(e) =>
              setRows(rows.map((x, j) => (j === i ? { ...x, provider: e.target.value } : x)))
            }
          />
          <input
            className="input"
            value={r.model}
            placeholder="Stronger model name"
            aria-label="Stronger model"
            onChange={(e) =>
              setRows(rows.map((x, j) => (j === i ? { ...x, model: e.target.value } : x)))
            }
          />
          <button
            className="ad-btn ad-btn-sm"
            onClick={() => setRows(rows.filter((_, j) => j !== i))}
          >
            Remove
          </button>
        </div>
      ))}
      <div className="ad-formrow">
        <button
          className="ad-btn ad-btn-sm"
          onClick={() => setRows([...rows, { provider: "", model: "" }])}
        >
          Add a provider
        </button>
        <button className="ad-btn ad-btn-primary" onClick={save}>
          Save
        </button>
      </div>
    </section>
  );
}

export function AiIssuesPage({ basePath }: { basePath: string }) {
  const [kind, setKind] = useState("");
  const [data, setData] = useState<{ summary: any; events: any[] } | null>(null);
  const load = useCallback(
    () =>
      adminApi
        .aiEvents(basePath, { days: 14, ...(kind ? { kind } : {}) })
        .then(setData)
        .catch(() => toast.error("Could not load")),
    [basePath, kind],
  );
  useEffect(() => {
    load();
  }, [load]);
  if (!data) return <p className="ad-empty">Loading...</p>;
  const s = data.summary;
  const top = Math.max(...s.by_operation.map((o: any) => o.count), 1);
  return (
    <div className="ad-stack">
      <section className="ad-tiles">
        <div className="ad-tile">
          <div className="ad-tile-label">AI failures, 14 days</div>
          <div className="ad-tile-value">{s.failures}</div>
          <div className="ad-tile-sub">each one refunded the user</div>
        </div>
        <div className="ad-tile">
          <div className="ad-tile-label">Sent to a stronger model</div>
          <div className="ad-tile-value">{s.escalations}</div>
          <div className="ad-tile-sub">hard chat questions</div>
        </div>
        <div className="ad-tile">
          <div className="ad-tile-label">Most failures in</div>
          <div className="ad-tile-value ad-tile-text">
            {s.by_operation[0]
              ? OPERATION[s.by_operation[0].operation] || s.by_operation[0].operation
              : "Nothing"}
          </div>
          <div className="ad-tile-sub">
            {s.by_operation[0]
              ? `${s.by_operation[0].count} ${s.by_operation[0].count === 1 ? "time" : "times"}`
              : "all quiet"}
          </div>
        </div>
      </section>
      <div className="ad-grid2">
        <section className="ad-panel">
          <header className="ad-panel-h">
            <h2>Where AI fails</h2>
          </header>
          {s.by_operation.length === 0 && (
            <p className="ad-empty">No AI failures in this period.</p>
          )}
          {s.by_operation.map((o: any) => (
            <div key={o.operation} className="ad-hbar">
              <div className="ad-hbar-top">
                <span>{OPERATION[o.operation] || o.operation}</span>
                <span className="ad-muted">{o.count}</span>
              </div>
              <div className="ad-hbar-track">
                <div style={{ width: `${(o.count / top) * 100}%`, background: "var(--warning)" }} />
              </div>
            </div>
          ))}
        </section>
        <ChatRouting basePath={basePath} />
      </div>
      <section className="ad-panel">
        <header className="ad-panel-h">
          <h2>Recent events</h2>
          <span className="ad-chips">
            {[
              ["", "All"],
              ["ai_failure", "Failures"],
              ["chat_escalated", "Stronger model used"],
            ].map(([k, l]) => (
              <button
                key={k}
                className={`ad-chip ${kind === k ? "is-on" : ""}`}
                onClick={() => setKind(k)}
              >
                {l}
              </button>
            ))}
          </span>
        </header>
        {data.events.length === 0 && <p className="ad-empty">Nothing here.</p>}
        {data.events.map((e) => (
          <div key={e.id} className="ad-event">
            <Led state={e.kind === "ai_failure" ? "bad" : "ok"} />
            <div>
              <div>
                <strong>{OPERATION[e.operation] || e.operation}</strong>{" "}
                <span className="ad-muted">
                  {e.kind === "chat_escalated"
                    ? `went to ${e.to_model} (was ${e.from_model})`
                    : e.detail}
                </span>
              </div>
              <div className="ad-muted ad-event-meta">
                {when(e.at)}
                {e.email ? ` · ${e.email}` : ""}
                {e.model && e.kind === "ai_failure" ? ` · ${e.provider} ${e.model}` : ""}
                {e.reasons?.length ? ` · why: ${e.reasons.join(", ")}` : ""}
              </div>
            </div>
          </div>
        ))}
      </section>
    </div>
  );
}

/* ---------- Earnings ---------- */
const money = (n: number) => `$${n.toFixed(2)}`;

export function EarningsPage({ basePath }: { basePath: string }) {
  const [d, setD] = useState<any>(null);
  const [err, setErr] = useState(false);
  useEffect(() => {
    adminApi
      .earnings(basePath)
      .then(setD)
      .catch(() => setErr(true));
  }, [basePath]);

  if (err) return <p className="ad-empty">Could not load earnings.</p>;
  if (!d) return <p className="ad-empty">Loading...</p>;

  const m = d.month;
  return (
    <div className="ad-page">
      <div className="ad-grid2">
        <section className="ad-panel">
          <header className="ad-panel-h">
            <h2>All time</h2>
          </header>
          <Line state="ok" label="Paid to us" value={money(d.revenue_usd)} />
          <Line state="off" label="AI cost, all users" value={money(d.ai_cost_usd)} />
          <Line
            state={d.left_usd < 0 ? "bad" : "ok"}
            label="Left after AI cost"
            value={money(d.left_usd)}
          />
        </section>
        <section className="ad-panel">
          <header className="ad-panel-h">
            <h2>This month</h2>
          </header>
          <Line state="ok" label="Paid to us" value={money(m.revenue_usd)} />
          <Line state="off" label="AI cost" value={money(m.ai_cost_usd)} />
          <Line state="off" label="Job source plans (monthly)" value={money(m.job_plans_usd)} />
          <Line
            state={m.left_usd < 0 ? "bad" : "ok"}
            label="Left after costs"
            value={money(m.left_usd)}
          />
        </section>
      </div>

      <section className="ad-panel">
        <header className="ad-panel-h">
          <h2>Who paid</h2>
          <span>{d.payers.length || "Nobody yet"}</span>
        </header>
        {d.payers.length === 0 && (
          <p className="ad-empty">
            Record the amount when you add credits to a user (Users, Recharge credits) and they show
            up here.
          </p>
        )}
        {d.payers.map((p: any) => (
          <div key={p.user_id} className="earn-row">
            <div>
              <strong>{p.name || p.email}</strong>
              <div className="ad-muted">{p.email}</div>
            </div>
            <div>
              <strong>{money(p.paid_usd)}</strong>
              <div className="ad-muted">
                {p.payments} payment{p.payments === 1 ? "" : "s"}
              </div>
            </div>
            <div className="earn-use">
              <div className="earn-bar" aria-hidden="true">
                <i style={{ width: `${Math.min(100, p.used_pct)}%` }} />
              </div>
              <div className="ad-muted">
                Used {p.credits_used.toLocaleString()} of {p.credits_bought.toLocaleString()}{" "}
                credits ({p.used_pct}%), {p.credits_left.toLocaleString()} left
              </div>
            </div>
            <div>
              <strong>{money(p.left_usd)}</strong>
              <div className="ad-muted">after {money(p.ai_cost_usd)} AI cost</div>
            </div>
          </div>
        ))}
      </section>

      {d.recent.length > 0 && (
        <section className="ad-panel">
          <header className="ad-panel-h">
            <h2>Recent payments</h2>
          </header>
          {d.recent.map((r: any, i: number) => (
            <div key={i} className="earn-recent">
              <span>{new Date(r.at).toLocaleDateString()}</span>
              <span>{r.email}</span>
              <strong>{money(r.paid_usd)}</strong>
              <span className="ad-muted">
                {r.credits.toLocaleString()} credits{r.note ? `, ${r.note}` : ""}
              </span>
            </div>
          ))}
        </section>
      )}
    </div>
  );
}
