import { useCallback, useEffect, useState } from "react";
import { toast } from "react-hot-toast";
import { adminApi } from "../api";
import { SOURCE, errText, providerName, when } from "./names";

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
  state?: "ok" | "warn" | "bad" | "off";
  label: string;
  value?: string;
}) {
  return (
    <div className="ad-line">
      {state && <Led state={state} />}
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
      <section className={`ad-verdict is-${h.overall} ad-verdict-row`}>
        <h2>
          <span className="ad-led" aria-hidden="true" />
          {verdict}
        </h2>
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
      {h.commits?.length > 0 && (
        <section className="ad-panel">
          <header className="ad-panel-h">
            <h2>Running version</h2>
            <span>The code the server started with</span>
          </header>
          {h.commits.map((c: any, i: number) => (
            <div key={c.hash} className="ad-commit">
              <code>{c.hash}</code>
              <span>{i === 0 ? <strong>{c.subject}</strong> : c.subject}</span>
              <span className="ad-muted">{when(c.at)}</span>
            </div>
          ))}
        </section>
      )}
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
    <div className="ad-stack">
      <div className="ad-grid2">
        <section className="ad-panel ad-sum">
          <header className="ad-panel-h">
            <h2>All time</h2>
          </header>
          <Line label="Paid to us" value={money(d.revenue_usd)} />
          <Line label="AI cost, all users" value={money(d.ai_cost_usd)} />
          <Line
            state={d.left_usd < 0 ? "bad" : undefined}
            label="Left after AI cost"
            value={money(d.left_usd)}
          />
        </section>
        <section className="ad-panel ad-sum">
          <header className="ad-panel-h">
            <h2>This month</h2>
          </header>
          <Line label="Paid to us" value={money(m.revenue_usd)} />
          <Line label="AI cost" value={money(m.ai_cost_usd)} />
          <Line label="Job source plans (monthly)" value={money(m.job_plans_usd)} />
          <Line
            state={m.left_usd < 0 ? "bad" : undefined}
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
