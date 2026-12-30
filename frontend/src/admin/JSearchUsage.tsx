import { useCallback, useEffect, useState } from "react";
import { toast } from "react-hot-toast";
import { adminApi } from "../api";
import type { SearchRequestRow, SearchUsage } from "../types";

const errText = (e: any) =>
  typeof e?.response?.data?.detail === "string" ? e.response.data.detail : "Something went wrong";
const PAGE = 50;

function Tile({
  label,
  value,
  sub,
  tone,
}: {
  label: string;
  value: string;
  sub?: string;
  tone?: string;
}) {
  return (
    <div className="ad-tile" data-tone={tone}>
      <div className="ad-tile-label">{label}</div>
      <div className="ad-tile-value">{value}</div>
      {sub && <div className="ad-tile-sub">{sub}</div>}
    </div>
  );
}

/** JSearch requests per month: totals, settings and the request log. */
export function JSearchUsagePage({ basePath }: { basePath: string }) {
  const [u, setU] = useState<SearchUsage | null>(null);
  const [form, setForm] = useState({ free: "", total: "", daily: "", paid: false });
  const [rows, setRows] = useState<SearchRequestRow[]>([]);
  const [total, setTotal] = useState(0);
  const [filter, setFilter] = useState({ user: "", date_from: "", date_to: "", tier: "", ok: "" });
  const [skip, setSkip] = useState(0);
  const [error, setError] = useState("");

  const loadUsage = useCallback(async () => {
    const next = await adminApi.searchUsage(basePath);
    setU(next);
    setForm({
      free: String(next.free_cap),
      total: String(next.total_cap),
      daily: String(next.per_user_daily_limit),
      paid: next.allow_paid,
    });
  }, [basePath]);
  const loadRows = useCallback(async () => {
    const params: Record<string, string | number> = { skip, limit: PAGE };
    for (const [k, v] of Object.entries(filter)) if (v) params[k] = v;
    const r = await adminApi.searchRequests(basePath, params);
    setRows(r.requests);
    setTotal(r.total);
  }, [basePath, filter, skip]);

  useEffect(() => {
    loadUsage().catch(() => toast.error("Could not load usage"));
  }, [loadUsage]);
  useEffect(() => {
    loadRows().catch(() => toast.error("Could not load requests"));
  }, [loadRows]);

  if (!u) return <p className="ad-empty">Loading...</p>;
  const save = async () => {
    setError("");
    try {
      await adminApi.saveSearchSettings(basePath, {
        monthly_free_cap: Number(form.free),
        monthly_total_cap: Number(form.total),
        per_user_daily_limit: Number(form.daily),
        allow_paid: form.paid,
      });
      toast.success("Saved");
      await loadUsage();
    } catch (e) {
      setError(errText(e));
    }
  };
  const used = u.free_cap ? Math.round((u.requests_used / u.free_cap) * 100) : 100;
  const tone = u.free_left <= 0 ? "bad" : u.warning ? "warn" : "ok";
  const set = (patch: Partial<typeof filter>) => {
    setSkip(0);
    setFilter({ ...filter, ...patch });
  };

  return (
    <div className="ad-stack">
      {!u.key_set && (
        <p role="alert" className="ad-note">
          JSearch is not connected yet: add OPENWEBNINJA_API_KEY on the server. Until then it is
          skipped and the other job sources keep running.
        </p>
      )}
      {u.free_left <= 0 && u.key_set && (
        <p role="alert" className="ad-note">
          The monthly request limit is reached. Searches carry on from saved results until the month
          changes
          {u.allow_paid
            ? ", or the paid total is reached"
            : ", unless you allow paid requests below"}
          .
        </p>
      )}
      {u.warning && u.free_left > 0 && u.key_set && (
        <p role="alert" className="ad-note">
          {used}% of this month&apos;s free requests are used ({u.requests_used} of {u.free_cap}).
        </p>
      )}
      <div className="ad-tiles">
        <Tile
          label="Requests this month"
          value={`${u.requests_used} of ${u.free_cap}`}
          sub={`${u.free_left} free left. ${u.requests_failed} failed (they count)`}
          tone={tone}
        />
        <Tile
          label="Paid requests"
          value={String(u.paid_used)}
          sub={u.allow_paid ? "Allowed" : "Off"}
        />
        <Tile
          label="Spend this month"
          value={`$${u.spend_usd.toFixed(3)}`}
          sub={`Paid stops at ${u.total_cap} requests in total`}
        />
        <Tile
          label="Runs out"
          value={u.run_out_date ?? "Not this month"}
          sub={`${u.per_day_allowance} requests a day left. ${u.days_left} days to go`}
        />
      </div>
      <section className="ad-panel">
        <header className="ad-panel-h">
          <h2>Requests needed a month</h2>
        </header>
        <p className="ad-muted ad-lead">
          One fresh search a day for the main role (answers are kept 24 hours), against the{" "}
          {u.free_cap} free requests. The month resets on the calendar month (not confirmed with
          OpenWeb Ninja).
        </p>
        <div className="ad-tiles">
          {Object.entries(u.needed_per_month).map(([n, need]) => (
            <Tile
              key={n}
              label={Number(n) === 1 ? "1 location" : `${n} locations`}
              value={`${need} of ${u.free_cap}`}
              sub={
                need <= u.free_cap ? `${u.free_cap - need} to spare` : `${need - u.free_cap} over`
              }
              tone={need <= u.free_cap ? "ok" : "bad"}
            />
          ))}
        </div>
      </section>
      <section className="ad-panel">
        <header className="ad-panel-h">
          <h2>Settings</h2>
        </header>
        <div className="ad-grid3">
          <label className="ops-field">
            <span>Free requests a month</span>
            <input
              className="input"
              aria-label="Free requests a month"
              value={form.free}
              inputMode="numeric"
              onChange={(e) => setForm({ ...form, free: e.target.value })}
            />
          </label>
          <label className="ops-field">
            <span>Monthly total, free + paid</span>
            <input
              className="input"
              aria-label="Monthly total"
              value={form.total}
              inputMode="numeric"
              onChange={(e) => setForm({ ...form, total: e.target.value })}
            />
          </label>
          <label className="ops-field">
            <span>Daily limit per user (extra roles and manual searches)</span>
            <input
              className="input"
              aria-label="Daily limit per user"
              value={form.daily}
              inputMode="numeric"
              onChange={(e) => setForm({ ...form, daily: e.target.value })}
            />
          </label>
        </div>
        <label className="ad-switch">
          <input
            type="checkbox"
            checked={form.paid}
            onChange={(e) => setForm({ ...form, paid: e.target.checked })}
          />{" "}
          Allow paid requests ($0.005 each, up to the monthly total)
        </label>
        {error && (
          <p role="alert" className="ad-note">
            {error}
          </p>
        )}
        <div className="ops-actions" style={{ marginTop: 14 }}>
          <button className="btn btn-primary" onClick={save}>
            Save settings
          </button>
        </div>
      </section>
      <section className="ad-panel">
        <header className="ad-panel-h">
          <h2>Requests ({total})</h2>
        </header>
        <div className="ad-filters">
          <input
            className="input"
            aria-label="User"
            placeholder="User email or id"
            value={filter.user}
            onChange={(e) => set({ user: e.target.value })}
          />
          <input
            className="input"
            type="date"
            aria-label="From"
            value={filter.date_from}
            onChange={(e) => set({ date_from: e.target.value })}
          />
          <input
            className="input"
            type="date"
            aria-label="To"
            value={filter.date_to}
            onChange={(e) => set({ date_to: e.target.value })}
          />
          <select
            className="input"
            aria-label="Kind"
            value={filter.tier}
            onChange={(e) => set({ tier: e.target.value })}
          >
            <option value="">Free, paid and cache</option>
            <option value="free">Free</option>
            <option value="paid">Paid</option>
            <option value="cache">Cache hits</option>
          </select>
          <select
            className="input"
            aria-label="Result"
            value={filter.ok}
            onChange={(e) => set({ ok: e.target.value })}
          >
            <option value="">Any result</option>
            <option value="yes">Worked</option>
            <option value="no">Failed</option>
          </select>
        </div>
        <div className="ad-scroll">
          <table className="ad-table">
            <thead>
              <tr>
                <th>Time</th>
                <th>User</th>
                <th>Location</th>
                <th>Query</th>
                <th>Run</th>
                <th>Result</th>
                <th className="is-num">Jobs</th>
                <th className="is-num">New</th>
                <th>Kind</th>
                <th className="is-num">Cost</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((r) => (
                <tr key={r.id}>
                  <td>{new Date(r.at).toLocaleString()}</td>
                  <td>{r.user_email || r.user_id}</td>
                  <td>{r.location}</td>
                  <td>{r.query}</td>
                  <td>{r.trigger}</td>
                  <td className={r.ok ? "" : "is-bad"}>
                    {r.ok ? "ok" : `failed ${r.status ?? ""}`}
                  </td>
                  <td className="is-num">{r.jobs_returned}</td>
                  <td className="is-num">{r.jobs_new}</td>
                  <td>{r.tier}</td>
                  <td className="is-num">${r.cost_usd.toFixed(3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        {rows.length === 0 && <p className="ad-empty">No requests match.</p>}
        <div className="ad-pager">
          <button
            className="ad-btn"
            disabled={skip === 0}
            onClick={() => setSkip(Math.max(0, skip - PAGE))}
          >
            Newer
          </button>
          <button
            className="ad-btn"
            disabled={skip + PAGE >= total}
            onClick={() => setSkip(skip + PAGE)}
          >
            Older
          </button>
        </div>
      </section>
    </div>
  );
}
