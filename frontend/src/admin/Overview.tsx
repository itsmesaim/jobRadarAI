import { useCallback, useEffect, useState } from "react";
import { adminApi } from "../api";
import { providerName } from "./names";

export type View =
  | "plans"
  | "overview"
  | "users"
  | "models"
  | "billing"
  | "earnings"
  | "ai"
  | "inbox"
  | "mail"
  | "news"
  | "health"
  | "jsearch"
  | "log";

const usd = (n: number | null | undefined, d = 2) => (n == null ? "-" : `$${n.toFixed(d)}`);
const num = (n: number | null | undefined) => (n == null ? "-" : n.toLocaleString());

export function fmtUptime(sec: number) {
  const d = Math.floor(sec / 86400);
  const h = Math.floor((sec % 86400) / 3600);
  const m = Math.floor((sec % 3600) / 60);
  return d ? `${d}d ${h}h` : h ? `${h}h ${m}m` : `${m}m`;
}

function Figure({ label, value, sub }: { label: string; value: string; sub?: string }) {
  return (
    <div className="ad-figure">
      <dt>{label}</dt>
      <dd>{value}</dd>
      {sub && <dd className="ad-figure-sub">{sub}</dd>}
    </div>
  );
}

const TONE: Record<string, string> = {
  ok: "var(--accent)",
  low: "var(--warning)",
  empty: "var(--danger)",
};
/** Where a problem is fixed, in the words of the menu. */
const PLACE: Partial<Record<View, string>> = {
  health: "Health",
  ai: "AI issues",
  billing: "AI billing",
  log: "Logs",
  inbox: "Messages",
  users: "Users",
};

export function Overview({ basePath, go }: { basePath: string; go: (v: View) => void }) {
  const [o, setO] = useState<any>(null);
  const [h, setH] = useState<any>(null);
  const [b, setB] = useState<any>(null);
  const [box, setBox] = useState<any>(null);
  const [mh, setMh] = useState<any>(null);
  const [err, setErr] = useState(false);

  const load = useCallback(async () => {
    try {
      const [o1, h1, b1, i1] = await Promise.all([
        adminApi.overview(basePath),
        adminApi.healthReport(basePath),
        adminApi.billing(basePath),
        adminApi.inbox(basePath, "open"),
      ]);
      setO(o1);
      setH(h1);
      setB(b1);
      setBox(i1);
      adminApi
        .modelHealth(basePath)
        .then(setMh)
        .catch(() => setMh(null));
      setErr(false);
    } catch {
      setErr(true);
    }
  }, [basePath]);

  useEffect(() => {
    load();
    const t = setInterval(load, 30000);
    return () => clearInterval(t);
  }, [load]);

  if (err) return <p className="ad-empty">Could not load the overview. Is the backend running?</p>;
  if (!o || !h || !b) return <p className="ad-empty">Loading...</p>;

  const days = o.ai.spend_by_day as any[];
  const today = days[days.length - 1];
  const maxCost = Math.max(...days.map((d) => d.cost_usd), 0.000001);
  const anyCost = days.some((d) => d.cost_usd > 0);
  const maxCalls = Math.max(...days.map((d) => d.calls), 1);
  const per = o.credits.token_per_credit || 1000;

  // things that need the admin's attention, most urgent first
  const todo: { tone: "bad" | "warn"; text: string; view: View }[] = [];
  if (!h.database.ok)
    todo.push({ tone: "bad", text: "The database is not reachable.", view: "health" });
  if (mh?.latex && !mh.latex.ok)
    todo.push({
      tone: "bad",
      text: `PDF export is down: the LaTeX sandbox failed its startup check (${mh.latex.error}). Install bubblewrap on the server.`,
      view: "health",
    });
  (mh?.results || [])
    .filter((r: any) => !r.ok)
    .forEach((r: any) =>
      todo.push({
        tone: "bad",
        text: `Default ${r.label} model ${providerName(r.provider)} / ${r.model} failed its startup check: ${r.error} New users get "AI busy or unavailable" until it is fixed.`,
        view: "ai",
      }),
    );
  b.providers.forEach((p: any) => {
    if (p.status === "empty")
      todo.push({
        tone: "bad",
        text: `${providerName(p.provider)} balance is empty. Recharge it and record the payment.`,
        view: "billing",
      });
    else if (p.status === "low")
      todo.push({
        tone: "warn",
        text: `${providerName(p.provider)} is running low (${usd(p.remaining_usd)} left).`,
        view: "billing",
      });
    if (p.unpriced_models.length)
      todo.push({
        tone: "warn",
        text: `No price set for ${p.unpriced_models.join(", ")}, so its cost is not counted.`,
        view: "billing",
      });
  });
  (b.subscriptions || []).forEach((r: any) => {
    if (r.status === "overdue")
      todo.push({
        tone: "bad",
        text: `${r.label} plan is ${-r.days_left} day${r.days_left === -1 ? "" : "s"} past its payment date (${r.renews_on}). Pay it, then set the next date.`,
        view: "billing",
      });
    else if (r.status === "soon")
      todo.push({
        tone: "warn",
        text: `${r.label} plan renews on ${r.renews_on} (${r.days_left} day${r.days_left === 1 ? "" : "s"}). Pay it so searches keep working.`,
        view: "billing",
      });
  });
  (mh?.results || [])
    .filter((r: { source?: string }) => r.source === "env")
    .forEach((r: { label: string }) =>
      todo.push({
        tone: "bad",
        text: `No admin default model for ${r.label}. Running on the .env emergency fallback. Set one in AI models.`,
        view: "ai",
      }),
    );
  if (b?.credit_alerts?.catalog_unpriced?.length)
    todo.push({
      tone: "warn",
      text: `${b.credit_alerts.catalog_unpriced.length} model${b.credit_alerts.catalog_unpriced.length === 1 ? " has" : "s have"} no price. Set or approve a price for each.`,
      view: "billing",
    });
  (b?.credit_alerts?.unpriced_in_use || []).forEach((m: string) =>
    todo.push({
      tone: "bad",
      text: `${m} is in use with no price. Users are charged at the safe fallback rate. Set its price.`,
      view: "billing",
    }),
  );
  (b?.credit_alerts?.below_cost || []).forEach((m: string) =>
    todo.push({
      tone: "bad",
      text: `${m} sold below cost in the last 7 days. Check margin and prices.`,
      view: "billing",
    }),
  );
  if (!h.scheduler.running)
    todo.push({
      tone: "bad",
      text: "Background jobs are stopped. Auto search is not running.",
      view: "health",
    });
  if (!h.smtp)
    todo.push({
      tone: "warn",
      text: "Email sending is not set up. Replies and alerts cannot go out.",
      view: "health",
    });
  Object.entries(h.job_sources).forEach(([k, v]) => {
    if (!v) todo.push({ tone: "warn", text: `${k} key is not set.`, view: "health" });
  });
  if (h.crawl_failures_24h)
    todo.push({
      tone: "warn",
      text: `${h.crawl_failures_24h} user searches had a source problem in the last day.`,
      view: "log",
    });
  if (o.ai.failures_24h)
    todo.push({
      tone: "warn",
      text: `${o.ai.failures_24h} AI failure${o.ai.failures_24h === 1 ? "" : "s"} in the last day. See where they happen.`,
      view: "ai",
    });
  if (box.open_count)
    todo.push({
      tone: "warn",
      text: `${box.open_count} message${box.open_count === 1 ? "" : "s"} waiting for a reply.`,
      view: "inbox",
    });

  if (o.model_requests > 0)
    todo.push({
      tone: "warn",
      text: `${o.model_requests} user${o.model_requests === 1 ? "" : "s"} asked for a model.`,
      view: "users",
    });
  todo.sort((x, y) => Number(y.tone === "bad") - Number(x.tone === "bad"));

  const verdict =
    h.overall === "ok"
      ? "All systems normal"
      : h.overall === "warn"
        ? "A few things need you"
        : "Something is down";

  return (
    <div className="ad-stack">
      <header className={`ad-top ad-verdict is-${h.overall}`}>
        <h1>
          <span className="ad-led" aria-hidden="true" />
          {verdict}
        </h1>
        <p>
          Up for {fmtUptime(o.uptime_seconds)}. Database{" "}
          {h.database.ok ? `answers in ${h.database.ms} ms` : "is down"}. Last auto search:{" "}
          {h.scheduler.last_cycle_finished
            ? new Date(h.scheduler.last_cycle_finished).toLocaleString()
            : "not yet"}
          .
        </p>
        <button className="ad-btn" onClick={load}>
          Refresh
        </button>
      </header>

      <div className="ad-split">
        <section className="ad-panel ad-attention">
          <header className="ad-panel-h">
            <h2>Needs your attention</h2>
            <span>{todo.length || ""}</span>
          </header>
          {todo.length === 0 && <p className="ad-empty">All clear. Nothing needs you right now.</p>}
          {todo.map((t, i) => (
            <button
              key={i}
              className={`ad-todo${t.tone === "bad" ? " is-bad" : ""}`}
              onClick={() => go(t.view)}
            >
              <span className="ad-todo-dot" aria-hidden="true" />
              <span>{t.text}</span>
              <span className="ad-todo-go">{PLACE[t.view]}</span>
            </button>
          ))}
        </section>

        <dl className="ad-panel ad-figures">
          <Figure
            label="Users"
            value={num(o.users.total)}
            sub={`${o.users.new_7d} new this week`}
          />
          <Figure
            label="Active today"
            value={num(o.users.active_24h)}
            sub={`${o.users.active_7d} this week`}
          />
          <Figure
            label="Jobs pulled today"
            value={num(o.jobs.new_24h)}
            sub={`${num(o.jobs.total)} in total`}
          />
          <Figure
            label="AI spend today"
            value={usd(today.cost_usd)}
            sub={`${num(today.calls)} calls`}
          />
          <Figure
            label="Credits sold, left"
            value={num(Math.floor(o.credits.remaining_tokens / per))}
            sub={`held by ${o.credits.holders} user${o.credits.holders === 1 ? "" : "s"}`}
          />
          <Figure
            label="Failed searches"
            value={String(h.crawl_failures_24h)}
            sub="last 24 hours"
          />
        </dl>
      </div>

      <div className="ad-split">
        <section className="ad-panel">
          <header className="ad-panel-h">
            <h2>{anyCost ? "AI cost" : "AI calls"}, last 14 days</h2>
            {anyCost && <span>{usd(days.reduce((s, d) => s + d.cost_usd, 0))} in total</span>}
          </header>
          <div className="ad-chart" role="img" aria-label="Per day, the last one is today">
            <span className="ad-chart-max">{anyCost ? usd(maxCost) : num(maxCalls)}</span>
            <div className="ad-bars">
              {days.map((d, i) => (
                <div
                  key={d.day}
                  className={`ad-bar-col${i === days.length - 1 ? " is-today" : ""}`}
                  title={`${d.day}: ${usd(d.cost_usd, 4)}, ${d.calls} calls`}
                >
                  <div
                    className="ad-bar"
                    style={{
                      height: `${((anyCost ? d.cost_usd / maxCost : d.calls / maxCalls) || 0) * 100}%`,
                    }}
                  />
                  <span>{Number(d.day.slice(8))}</span>
                </div>
              ))}
            </div>
          </div>
          {!anyCost && (
            <p className="ad-muted">
              No cost yet. Set model prices under{" "}
              <button className="ad-link" onClick={() => go("billing")}>
                AI billing
              </button>{" "}
              to see dollars.
            </p>
          )}
        </section>

        <section className="ad-panel">
          <header className="ad-panel-h">
            <h2>Provider balances</h2>
            <button className="ad-link" onClick={() => go("billing")}>
              Manage
            </button>
          </header>
          {b.providers.length === 0 && <p className="ad-empty">No AI usage yet.</p>}
          {b.providers.map((p: any) => (
            <div key={p.provider} className="ad-balance">
              <div className="ad-balance-top">
                <strong>{providerName(p.provider)}</strong>
                {p.status === "untracked" ? (
                  <span className="ad-muted">No payment recorded</span>
                ) : (
                  <strong style={{ color: p.status === "ok" ? undefined : TONE[p.status] }}>
                    {usd(p.remaining_usd)}
                  </strong>
                )}
              </div>
              {p.status !== "untracked" && (
                <div className="ad-meter">
                  <i
                    style={{
                      width: `${Math.max(0, Math.min(1, (p.remaining_usd ?? 0) / (p.paid_usd || 1))) * 100}%`,
                      background: TONE[p.status],
                    }}
                  />
                </div>
              )}
              <div className="ad-muted">
                {usd(p.month_cost_usd)} this month
                {p.runway_days != null && `, lasts about ${Math.floor(p.runway_days)} days`}
              </div>
            </div>
          ))}
        </section>
      </div>

      <div className="ad-split">
        <section className="ad-panel">
          <header className="ad-panel-h">
            <h2>Models in use, 30 days</h2>
          </header>
          {o.ai.by_model.length === 0 ? (
            <p className="ad-empty">No model usage yet.</p>
          ) : (
            <div className="ad-scroll">
              <table className="ad-table">
                <thead>
                  <tr>
                    <th>Model</th>
                    <th>Provider</th>
                    <th className="is-num">Calls</th>
                    <th className="is-num">Cost</th>
                  </tr>
                </thead>
                <tbody>
                  {o.ai.by_model.map((m: any) => (
                    <tr key={`${m.provider}${m.model}`}>
                      <td>
                        <strong>{m.model}</strong>
                      </td>
                      <td>{providerName(m.provider)}</td>
                      <td className="is-num">{num(m.calls)}</td>
                      <td className="is-num">{usd(m.cost_usd)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
        <section className="ad-panel">
          <header className="ad-panel-h">
            <h2>Biggest AI users this month</h2>
          </header>
          {o.ai.top_users.length === 0 && <p className="ad-empty">No usage yet.</p>}
          {o.ai.top_users.map((u: any) => (
            <div key={u.email} className="ad-row">
              <span>{u.email}</span>
              <span className="ad-muted">{num(Math.round(u.tokens / per))} credits</span>
            </div>
          ))}
        </section>
      </div>
    </div>
  );
}
