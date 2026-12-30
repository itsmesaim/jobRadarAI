import { useCallback, useEffect, useRef, useState } from "react";
import { toast } from "react-hot-toast";
import { adminApi } from "../api";
import { providerName } from "../admin/names";
import { Drawer } from "../admin/Drawer";
import { PROVIDERS } from "../utils/modelRows";
import { AdminCredits } from "./AdminCredits";

export type Tab = "health" | "billing" | "inbox" | "mail" | "news" | "log";

const KIND_LABEL: Record<string, string> = {
  more_credits: "More credits",
  bug: "Bug report",
  question: "Question",
  other: "Other",
};
const SOURCE_LABEL: Record<string, string> = {
  jooble: "Jooble",
  indeed: "Indeed",
  jsearch: "JSearch",
  ats: "Career boards",
};
const PROBLEM_LABEL: Record<string, string> = {
  quota: "out of quota",
  rate_limit: "rate limited",
  auth: "key rejected",
  network: "not responding",
  missing_key: "not connected yet, add its API key on the server",
};
const STATUS_LABEL: Record<string, string> = {
  ok: "OK",
  low: "Running low",
  empty: "Empty",
  untracked: "No balance recorded",
};
const STATUS_COLOR: Record<string, string> = {
  ok: "var(--success, #2f7d4f)",
  low: "var(--warning)",
  empty: "var(--danger, #b3261e)",
  untracked: "var(--text-secondary)",
  warn: "var(--warning)",
  bad: "var(--danger, #b3261e)",
};

const when = (iso?: string) => (iso ? new Date(iso).toLocaleString() : "never");
const usd = (n: number | null | undefined, d = 2) => (n == null ? "-" : `$${n.toFixed(d)}`);
const money = (n: number, currency: string) => `${currency === "EUR" ? "€" : "$"}${n.toFixed(2)}`;
const errText = (e: any) => {
  const d = e?.response?.data?.detail;
  return typeof d === "string" ? d : "Something went wrong";
};

function Dot({ status }: { status: string }) {
  return (
    <span
      aria-hidden="true"
      style={{
        display: "inline-block",
        width: 9,
        height: 9,
        borderRadius: "50%",
        background: STATUS_COLOR[status] || "var(--text-secondary)",
        marginRight: 6,
      }}
    />
  );
}

function Row({ label, ok, text }: { label: string; ok: boolean; text?: string }) {
  return (
    <div style={{ display: "flex", gap: 8, padding: "4px 0", fontSize: 14 }}>
      <Dot status={ok ? "ok" : "bad"} />
      <span style={{ minWidth: 150 }}>{label}</span>
      <span style={{ color: "var(--text-secondary)" }}>{text ?? (ok ? "OK" : "Problem")}</span>
    </div>
  );
}

function Health({ h }: { h: any }) {
  if (!h) return <p>Loading...</p>;
  return (
    <div>
      <p style={{ margin: "0 0 10px", fontWeight: 600 }}>
        <Dot status={h.overall} />
        {h.overall === "ok"
          ? "Everything works"
          : h.overall === "warn"
            ? "Needs attention"
            : "Something is down"}
      </p>
      <Row
        label="Database"
        ok={h.database.ok}
        text={h.database.ok ? `${h.database.ms} ms` : "Not reachable"}
      />
      <Row
        label="Background jobs"
        ok={h.scheduler.running}
        text={
          h.scheduler.running
            ? `Last auto search finished ${when(h.scheduler.last_cycle_finished)}`
            : "Scheduler stopped"
        }
      />
      <Row label="Email sending" ok={h.smtp} text={h.smtp ? "Configured" : "Not configured"} />
      {Object.entries(h.job_sources).map(([k, v]) => (
        <Row key={k} label={`${SOURCE_LABEL[k] || k} key`} ok={!!v} text={v ? "Set" : "Not set"} />
      ))}
      {Object.entries(h.providers).map(([k, v]) => (
        <Row key={k} label={`${k} key`} ok={!!v} text={v ? "Set" : "Not set"} />
      ))}
      <Row
        label="Failed searches (24h)"
        ok={h.crawl_failures_24h === 0}
        text={`${h.crawl_failures_24h} users`}
      />
      <Row label="Open messages" ok text={String(h.inbox_open)} />
      <Row
        label="Search cache"
        ok
        text={`${h.search_cache.hits} reused, ${h.search_cache.misses} fetched (since restart)`}
      />
    </div>
  );
}

function InboxActions({ basePath, m, reload }: { basePath: string; m: any; reload: () => void }) {
  const [open, setOpen] = useState<"" | "reply" | "credits">("");
  const [text, setText] = useState("");
  const [credits, setCredits] = useState("500");
  const [months, setMonths] = useState("1");
  const [paid, setPaid] = useState("");
  const [busy, setBusy] = useState(false);
  // One per grant: pressing again after a lost answer must not add the credits twice.
  const grantKey = useRef("");

  const reply = async (body: string) => {
    await adminApi.inboxReply(basePath, m.id, body);
  };
  const run = async (fn: () => Promise<unknown>, ok: string) => {
    setBusy(true);
    try {
      if ((await fn()) === false)
        toast.error("Credits added. The email did not go out.", { duration: 10000 });
      else toast.success(ok);
      setOpen("");
      setText("");
      reload();
    } catch (e) {
      toast.error(errText(e));
    } finally {
      setBusy(false);
    }
  };
  const grant = () =>
    run(async () => {
      const { email_sent } = await adminApi.grantCredits(basePath, m.id, {
        credits: Number(credits),
        months: months === "" ? null : Number(months),
        paid_usd: paid === "" ? null : Number(paid),
        key: grantKey.current,
      });
      grantKey.current = "";
      return email_sent;
    }, "Credits added and the user was told by email");

  return (
    <div style={{ marginTop: 6 }}>
      {open === "" && (
        <div style={{ display: "flex", gap: 8 }}>
          <button className="btn btn-secondary" onClick={() => setOpen("reply")}>
            Reply by email
          </button>
          {m.kind === "more_credits" && m.user_id && (
            <button
              className="btn btn-secondary"
              onClick={() => {
                grantKey.current ||= crypto.randomUUID();
                setOpen("credits");
              }}
            >
              Grant credits
            </button>
          )}
        </div>
      )}
      {open === "reply" && (
        <div style={{ display: "grid", gap: 8, maxWidth: 560 }}>
          <textarea
            className="input"
            rows={4}
            value={text}
            onChange={(e) => setText(e.target.value)}
            placeholder={`Reply to ${m.email}`}
            aria-label="Reply"
          />
          <div style={{ display: "flex", gap: 8 }}>
            <button
              className="btn btn-primary"
              disabled={busy || !text.trim()}
              onClick={() => run(() => reply(text), "Reply sent")}
            >
              Send reply and mark done
            </button>
            <button className="btn btn-ghost" onClick={() => setOpen("")}>
              Cancel
            </button>
          </div>
        </div>
      )}
      {open === "credits" && (
        <div style={{ display: "flex", gap: 8, flexWrap: "wrap", alignItems: "center" }}>
          <input
            className="input"
            style={{ width: 110 }}
            type="number"
            min="1"
            value={credits}
            onChange={(e) => setCredits(e.target.value)}
            aria-label="Credits"
          />
          <input
            className="input"
            style={{ width: 140 }}
            type="number"
            min="1"
            value={months}
            onChange={(e) => setMonths(e.target.value)}
            placeholder="Months (blank = lifetime)"
            aria-label="Months"
          />
          <input
            className="input"
            style={{ width: 150 }}
            type="number"
            min="0"
            step="0.01"
            value={paid}
            onChange={(e) => setPaid(e.target.value)}
            placeholder="Paid, USD (blank = gift)"
            aria-label="Amount the user paid in USD"
          />
          <button
            className="btn btn-primary"
            disabled={busy || !(Number(credits) > 0)}
            onClick={grant}
          >
            Add credits and email the user
          </button>
          <button className="btn btn-ghost" onClick={() => setOpen("")}>
            Cancel
          </button>
        </div>
      )}
    </div>
  );
}

function MailTab({ basePath, users }: { basePath: string; users: any[] }) {
  const [audience, setAudience] = useState<"user" | "all">("user");
  const [category, setCategory] = useState<"notice" | "promo">("notice");
  const [userId, setUserId] = useState("");
  const [subject, setSubject] = useState("");
  const [body, setBody] = useState("");
  const [count, setCount] = useState<number | null>(null);
  const [typed, setTyped] = useState("");
  const [busy, setBusy] = useState(false);
  const [history, setHistory] = useState<any[]>([]);

  const loadHistory = useCallback(async () => {
    try {
      setHistory((await adminApi.mailLog(basePath)).mail);
    } catch {
      /* non-fatal */
    }
  }, [basePath]);
  useEffect(() => {
    loadHistory();
  }, [loadHistory]);

  const payload = {
    audience,
    category,
    user_id: audience === "user" ? userId : null,
    subject,
    body,
  };
  const ready = subject.trim() && body.trim() && (audience === "all" || userId);

  const preview = async () => {
    setBusy(true);
    try {
      setCount((await adminApi.mailSend(basePath, { ...payload, dry_run: true })).recipients);
    } catch (e) {
      toast.error(errText(e));
    } finally {
      setBusy(false);
    }
  };
  const send = async () => {
    setBusy(true);
    try {
      const res = await adminApi.mailSend(basePath, {
        ...payload,
        confirm_count: audience === "all" ? count : null,
      });
      toast.success(res.message || "Sent");
      setSubject("");
      setBody("");
      setCount(null);
      setTyped("");
      loadHistory();
    } catch (e) {
      toast.error(errText(e));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="ops-cols">
      <div className="ops-card">
        <h3>Write an email</h3>
        <p className="ops-sub">
          Goes out from the app address. Plain text; the app wraps it in its own template.
        </p>
        <div className="ops-seg" role="group" aria-label="Send to">
          {(
            [
              ["user", "One user"],
              ["all", "Everyone"],
            ] as const
          ).map(([v, l]) => (
            <button
              key={v}
              type="button"
              className={audience === v ? "is-on" : ""}
              aria-pressed={audience === v}
              onClick={() => {
                setAudience(v);
                setCount(null);
                setTyped("");
              }}
            >
              {l}
            </button>
          ))}
        </div>
        {audience === "all" && (
          <label className="ops-field">
            <span>Kind of email</span>
            <select
              className="input"
              value={category}
              onChange={(e) => {
                setCategory(e.target.value as "notice" | "promo");
                setCount(null);
                setTyped("");
              }}
            >
              <option value="notice">Service notice (downtime, important changes): everyone</option>
              <option value="promo">Offers and new features: only people who opted in</option>
            </select>
          </label>
        )}
        {audience === "user" && (
          <label className="ops-field">
            <span>To</span>
            <select className="input" value={userId} onChange={(e) => setUserId(e.target.value)}>
              <option value="">Pick a user</option>
              {users.map((u) => (
                <option key={u.id} value={u.id}>
                  {u.email}
                </option>
              ))}
            </select>
          </label>
        )}
        <label className="ops-field">
          <span>Subject</span>
          <input
            className="input"
            value={subject}
            maxLength={150}
            onChange={(e) => setSubject(e.target.value)}
            placeholder="A short, clear subject"
          />
          <small className="ops-count">{subject.length}/150</small>
        </label>
        <label className="ops-field">
          <span>Message</span>
          <textarea
            className="input"
            rows={8}
            value={body}
            maxLength={5000}
            onChange={(e) => setBody(e.target.value)}
            placeholder="Write the message"
          />
          <small className="ops-count">{body.length}/5000</small>
        </label>
        {audience === "user" ? (
          <div className="ops-actions">
            <button className="btn btn-primary" disabled={busy || !ready} onClick={send}>
              Send email
            </button>
          </div>
        ) : count == null ? (
          <div className="ops-actions">
            <button className="btn btn-secondary" disabled={busy || !ready} onClick={preview}>
              Check who gets this
            </button>
          </div>
        ) : (
          <div className="ops-banner k-downtime">
            <div style={{ display: "grid", gap: 8, width: "100%" }}>
              <strong>
                This will email {count} {count === 1 ? "person" : "people"}. Type {count} to
                confirm.
              </strong>
              <div className="ops-actions">
                <input
                  className="input"
                  style={{ width: 90 }}
                  value={typed}
                  onChange={(e) => setTyped(e.target.value)}
                  aria-label="Confirm number"
                />
                <button
                  className="btn btn-primary"
                  disabled={busy || typed !== String(count)}
                  onClick={send}
                >
                  Send to everyone
                </button>
                <button
                  className="btn btn-ghost"
                  onClick={() => {
                    setCount(null);
                    setTyped("");
                  }}
                >
                  Cancel
                </button>
              </div>
            </div>
          </div>
        )}
      </div>
      <div className="ops-card">
        <h3>Sent</h3>
        <p className="ops-sub">The last emails you sent from here.</p>
        {history.length ? (
          <div className="ops-timeline">
            {history.map((h, i) => (
              <div key={i}>
                <span className="ops-dot" aria-hidden="true" />
                <span>{h.subject}</span>
                <small>
                  {when(h.at)} · {h.recipients} {h.recipients === 1 ? "person" : "people"}
                </small>
              </div>
            ))}
          </div>
        ) : (
          <div className="ops-empty">Nothing sent yet.</div>
        )}
      </div>
    </div>
  );
}

const KINDS: [string, string][] = [
  ["downtime", "Downtime"],
  ["feature", "New feature"],
  ["promo", "Offer or sale"],
  ["info", "Info"],
];

function NewsTab({ basePath }: { basePath: string }) {
  const [list, setList] = useState<any[]>([]);
  const [f, setF] = useState({
    kind: "info",
    title: "",
    body: "",
    link_url: "",
    link_label: "",
    starts_at: "",
    ends_at: "",
  });
  const load = useCallback(async () => {
    try {
      setList(await adminApi.announcements(basePath));
    } catch {
      /* non-fatal */
    }
  }, [basePath]);
  useEffect(() => {
    load();
  }, [load]);

  const create = async () => {
    try {
      await adminApi.announcementCreate(basePath, {
        kind: f.kind,
        title: f.title,
        body: f.body,
        link_url: f.link_url || null,
        link_label: f.link_label || null,
        starts_at: f.starts_at ? new Date(f.starts_at).toISOString() : null,
        ends_at: f.ends_at ? new Date(f.ends_at).toISOString() : null,
      });
      toast.success("Published. Users see it in the app.");
      setF({ ...f, title: "", body: "", link_url: "", link_label: "", starts_at: "", ends_at: "" });
      load();
    } catch (e) {
      toast.error(errText(e));
    }
  };

  return (
    <div className="ops-cols">
      <div className="ops-card">
        <h3>New announcement</h3>
        <p className="ops-sub">
          Shows a bar at the top of the app for every user until it ends or you turn it off. Users
          can dismiss it.
        </p>
        <div className="ops-seg" role="group" aria-label="Type">
          {KINDS.map(([k, l]) => (
            <button
              key={k}
              type="button"
              className={f.kind === k ? "is-on" : ""}
              aria-pressed={f.kind === k}
              onClick={() => setF({ ...f, kind: k })}
            >
              {l}
            </button>
          ))}
        </div>
        <label className="ops-field">
          <span>Title</span>
          <input
            className="input"
            maxLength={120}
            value={f.title}
            onChange={(e) => setF({ ...f, title: e.target.value })}
            placeholder="e.g. Planned maintenance on Sunday"
          />
        </label>
        <label className="ops-field">
          <span>Message</span>
          <textarea
            className="input"
            rows={3}
            maxLength={600}
            value={f.body}
            onChange={(e) => setF({ ...f, body: e.target.value })}
            placeholder="What should people know?"
          />
          <small className="ops-count">{f.body.length}/600</small>
        </label>
        <div className="ops-field-row">
          <label className="ops-field">
            <span>Starts (optional)</span>
            <input
              className="input"
              type="datetime-local"
              value={f.starts_at}
              onChange={(e) => setF({ ...f, starts_at: e.target.value })}
            />
          </label>
          <label className="ops-field">
            <span>Ends (optional)</span>
            <input
              className="input"
              type="datetime-local"
              value={f.ends_at}
              onChange={(e) => setF({ ...f, ends_at: e.target.value })}
            />
          </label>
        </div>
        <div className="ops-field-row">
          <label className="ops-field">
            <span>Link (optional)</span>
            <input
              className="input"
              value={f.link_url}
              onChange={(e) => setF({ ...f, link_url: e.target.value })}
              placeholder="/settings or https://..."
            />
          </label>
          <label className="ops-field">
            <span>Link text</span>
            <input
              className="input"
              maxLength={40}
              value={f.link_label}
              onChange={(e) => setF({ ...f, link_label: e.target.value })}
              placeholder="Learn more"
            />
          </label>
        </div>
        <span className="ops-label">Preview</span>
        <div className={`ops-banner k-${f.kind}`} style={{ margin: "6px 0 14px" }}>
          <div>
            <strong>{f.title || "Your title"}</strong>
            <p>{f.body || "Your message shows here."}</p>
            {f.link_url && <span className="ops-fakelink">{f.link_label || "Learn more"}</span>}
          </div>
        </div>
        <div className="ops-actions">
          <button
            className="btn btn-primary"
            disabled={!f.title.trim() || !f.body.trim()}
            onClick={create}
          >
            Publish
          </button>
        </div>
      </div>

      <div>
        <h3 className="ops-h">Published</h3>
        {list.length ? (
          list.map((a) => (
            <div key={a.id} className={`ops-card ops-news-item ${a.active ? "" : "is-off"}`}>
              <div className="ops-item-head">
                <span className={`ops-dot ${a.active ? "" : "is-off"}`} aria-hidden="true" />
                <strong>{a.title}</strong>
                <span className={`ops-chip k-${a.kind}`}>
                  {KINDS.find(([k]) => k === a.kind)?.[1]}
                </span>
                <span className="ops-head-end">
                  <button
                    className="btn btn-ghost"
                    onClick={async () => {
                      await adminApi.announcementToggle(basePath, a.id, !a.active);
                      load();
                    }}
                  >
                    {a.active ? "Turn off" : "Turn on"}
                  </button>
                  <button
                    className="btn btn-ghost"
                    onClick={async () => {
                      if (window.confirm("Delete this announcement?")) {
                        await adminApi.announcementDelete(basePath, a.id);
                        load();
                      }
                    }}
                  >
                    Delete
                  </button>
                </span>
              </div>
              <div style={{ fontSize: 14, color: "var(--text-secondary)", lineHeight: 1.5 }}>
                {a.body}
              </div>
              <small style={{ color: "var(--text-muted)" }}>
                {a.active ? "Live" : "Off"}
                {a.ends_at ? ` · until ${when(a.ends_at)}` : ""}
              </small>
            </div>
          ))
        ) : (
          <div className="ops-empty">Nothing published.</div>
        )}
      </div>
    </div>
  );
}

function RenewalRow({
  row,
  onSave,
}: {
  row: any;
  onSave: (source: string, renews_on: string, monthly_usd: string) => void;
}) {
  const [date, setDate] = useState<string>(row.renews_on || "");
  const [price, setPrice] = useState<string>(
    row.monthly_usd == null ? "" : String(row.monthly_usd),
  );
  const note =
    row.status === "overdue"
      ? `Overdue by ${-row.days_left} day${row.days_left === -1 ? "" : "s"}`
      : row.status === "soon"
        ? `Renews in ${row.days_left} day${row.days_left === 1 ? "" : "s"}`
        : row.status === "ok"
          ? `${row.days_left} days left`
          : "No date set";
  return (
    <div className="bill-sub">
      <strong>{row.label}</strong>
      <span className={`bill-sub-note is-${row.status}`}>{note}</span>
      <input
        className="input"
        type="date"
        aria-label={`${row.label} next payment date`}
        value={date}
        onChange={(e) => setDate(e.target.value)}
      />
      <input
        className="input"
        type="number"
        min="0"
        step="0.01"
        placeholder="USD a month"
        aria-label={`${row.label} price a month in USD`}
        value={price}
        onChange={(e) => setPrice(e.target.value)}
      />
      <button className="btn btn-secondary" onClick={() => onSave(row.source, date, price)}>
        Save
      </button>
    </div>
  );
}

const BILL_PARTS = [
  ["balances", "Balances"],
  ["prices", "Prices"],
  ["credits", "Credits and margin"],
] as const;

function Billing({ basePath, data, reload }: { basePath: string; data: any; reload: () => void }) {
  const [part, setPart] = useState<(typeof BILL_PARTS)[number][0]>("balances");
  const [form, setForm] = useState<"" | "pay" | "price">("");
  const [paid, setPaid] = useState("");
  const [provider, setProvider] = useState("openai");
  const [amount, setAmount] = useState("");
  const [note, setNote] = useState("");
  const [pay, setPay] = useState({ currency: "EUR", vat: "23", rate: "", seller: "" });
  const [price, setPrice] = useState({
    provider: "openai",
    model: "",
    input: "",
    output: "",
    cached: "",
    embedding: "",
    currency: "EUR",
    rate: "",
    seller: "",
  });

  if (!data) return <p>Loading...</p>;

  const topup = async () => {
    try {
      await adminApi.billingTopup(basePath, provider.trim().toLowerCase(), {
        amount: Number(amount),
        currency: pay.currency,
        usd_rate: pay.rate === "" ? null : Number(pay.rate),
        vat_pct: Number(pay.vat || 0),
        seller: pay.seller,
        note,
      });
      toast.success("Recorded");
      setForm("");
      setAmount("");
      setNote("");
      reload();
    } catch (e) {
      toast.error(errText(e));
    }
  };
  const savePrice = async () => {
    try {
      await adminApi.billingPrice(basePath, {
        provider: price.provider.trim().toLowerCase(),
        model: price.model.trim(),
        input_per_m: Number(price.input),
        output_per_m: Number(price.output),
        embedding_per_m: Number(price.embedding || 0),
        cached_input_per_m: price.cached === "" ? null : Number(price.cached),
        currency: price.currency,
        usd_rate: price.rate === "" ? null : Number(price.rate),
        seller: price.seller,
      });
      toast.success("Price saved");
      setForm("");
      setPrice({ ...price, model: "", input: "", output: "", cached: "", embedding: "" });
      reload();
    } catch (e) {
      toast.error(errText(e));
    }
  };
  const saveRenewal = async (source: string, renews_on: string, monthly_usd: string) => {
    try {
      await adminApi.billingRenewal(basePath, source, renews_on, monthly_usd);
      toast.success("Saved");
      reload();
    } catch (e) {
      toast.error(errText(e));
    }
  };
  const setLow = async (p: string, current: number | null) => {
    const v = window.prompt(
      `Remind me to recharge ${p} when it falls under (USD)`,
      String(current ?? 2),
    );
    if (v == null) return;
    try {
      await adminApi.billingThreshold(basePath, p, Number(v));
      reload();
    } catch (e) {
      toast.error(errText(e));
    }
  };

  const totalMonth = data.providers.reduce((t: number, p: any) => t + (p.month_cost_usd || 0), 0);
  const totalWeek = data.providers.reduce((t: number, p: any) => t + (p.week_cost_usd || 0), 0);
  const unpricedN = data.credit_alerts?.catalog_unpriced?.length || 0;
  const payments = data.providers.find((p: any) => p.provider === paid);
  const plans = (data.subscriptions || []).reduce(
    (n: number, r: any) => n + (r.monthly_usd ?? 0),
    0,
  );

  return (
    <div className="ad-stack">
      <div className="ops-seg bill-tabs" role="group" aria-label="Part of AI billing">
        {BILL_PARTS.map(([id, label]) => (
          <button
            key={id}
            type="button"
            className={part === id ? "is-on" : ""}
            aria-pressed={part === id}
            onClick={() => setPart(id)}
          >
            {label}
            {id === "prices" && unpricedN > 0 && (
              <small className="is-bad">{unpricedN} missing</small>
            )}
          </button>
        ))}
      </div>

      {part === "balances" && (
        <>
          <section className="ad-tiles">
            {[
              ["AI cost this month", usd(totalMonth), ""],
              ["AI cost, last 7 days", usd(totalWeek), ""],
              [
                "Left with providers",
                usd(data.providers.reduce((n: number, p: any) => n + (p.remaining_usd ?? 0), 0)),
                "where you recorded a payment",
              ],
              ["Job source plans", `${usd(plans)} a month`, ""],
            ].map(([label, value, sub]) => (
              <div key={label} className="ad-tile">
                <div className="ad-tile-label">{label}</div>
                <div className="ad-tile-value">{value}</div>
                {sub && <div className="ad-tile-sub">{sub}</div>}
              </div>
            ))}
          </section>
          <section className="ad-panel">
            <header className="ad-panel-h">
              <h2>AI providers</h2>
              <button className="btn btn-primary" onClick={() => setForm("pay")}>
                Record a payment
              </button>
            </header>
            {data.providers.length === 0 ? (
              <p className="ad-empty">No AI usage yet. Record a payment to track a balance.</p>
            ) : (
              <div className="ad-scroll">
                <table className="ad-table bill-table">
                  <thead>
                    <tr>
                      <th>Provider</th>
                      <th>Balance left</th>
                      <th className="is-num">Lasts</th>
                      <th className="is-num">7 days</th>
                      <th className="is-num">This month</th>
                      <th>Last payment</th>
                      <th aria-label="Actions" />
                    </tr>
                  </thead>
                  <tbody>
                    {data.providers.map((p: any) => {
                      const last = p.topups[p.topups.length - 1];
                      const tracked = p.status !== "untracked";
                      return (
                        <tr key={p.provider}>
                          <td>
                            <strong>{providerName(p.provider)}</strong>
                            {p.unpriced_models.length > 0 && (
                              <button className="ad-link is-bad" onClick={() => setPart("prices")}>
                                No price: {p.unpriced_models.join(", ")}
                              </button>
                            )}
                          </td>
                          <td>
                            {tracked ? (
                              <div className="bill-left">
                                <span>
                                  <b
                                    style={
                                      p.status === "ok" ? {} : { color: STATUS_COLOR[p.status] }
                                    }
                                  >
                                    {usd(p.remaining_usd)}
                                  </b>{" "}
                                  of {usd(p.paid_usd)}
                                </span>
                                <div className="ad-meter">
                                  <i
                                    style={{
                                      width: `${Math.max(0, Math.min(1, (p.remaining_usd ?? 0) / (p.paid_usd || 1))) * 100}%`,
                                      background:
                                        p.status === "ok" ? undefined : STATUS_COLOR[p.status],
                                    }}
                                  />
                                </div>
                              </div>
                            ) : (
                              <span className="ad-muted">No payment recorded</span>
                            )}
                          </td>
                          <td className="is-num">
                            {p.runway_days != null ? `${Math.floor(p.runway_days)} days` : ""}
                          </td>
                          <td className="is-num">{usd(p.week_cost_usd)}</td>
                          <td className="is-num">{usd(p.month_cost_usd)}</td>
                          <td>
                            {last && (
                              <button
                                className="ad-link"
                                onClick={() => setPaid(paid === p.provider ? "" : p.provider)}
                                aria-expanded={paid === p.provider}
                              >
                                {last.total_paid != null
                                  ? money(last.total_paid, last.currency)
                                  : usd(last.amount_usd)}{" "}
                                on {new Date(last.at).toLocaleDateString()}
                              </button>
                            )}
                          </td>
                          <td className="is-num">
                            {tracked && (
                              <button
                                className="ad-btn ad-btn-sm"
                                onClick={() => setLow(p.provider, p.low_usd)}
                              >
                                Warn below {usd(p.low_usd)}
                              </button>
                            )}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
            {payments && (
              <div className="bill-paid">
                <strong>Payments to {providerName(payments.provider)}</strong>
                {[...payments.topups].reverse().map((t: any, i: number) => (
                  <div key={i} className="ad-row">
                    <span>
                      {t.total_paid != null
                        ? `${money(t.amount, t.currency)} + ${t.vat_pct}% VAT = ${money(t.total_paid, t.currency)}`
                        : usd(t.amount_usd)}
                      {t.seller ? `, ${t.seller}` : ""}
                      {t.note ? ` (${t.note})` : ""}
                    </span>
                    <span className="ad-muted">{new Date(t.at).toLocaleDateString()}</span>
                  </div>
                ))}
                {Object.entries(payments.paid_totals || {}).map(([currency, t]: [string, any]) => (
                  <div key={currency} className="ad-row">
                    <strong>{money(t.total, currency)} in total</strong>
                    <span className="ad-muted">
                      {money(t.net, currency)} + {money(t.vat, currency)} VAT
                    </span>
                  </div>
                ))}
              </div>
            )}
          </section>
          <section className="ad-panel">
            <header className="ad-panel-h">
              <h2>Job source plans</h2>
              <span>You get an email 5 days before each payment</span>
            </header>
            {(data.subscriptions || []).map((r: any) => (
              <RenewalRow
                key={`${r.source}:${r.renews_on}:${r.monthly_usd}`}
                row={r}
                onSave={saveRenewal}
              />
            ))}
          </section>
        </>
      )}

      {part === "prices" && (
        <AdminCredits
          basePath={basePath}
          part="prices"
          prices={data.prices}
          onSetPrice={() => setForm("price")}
        />
      )}

      {form === "pay" && (
        <Drawer
          title="Record a payment"
          sub={<p>What you paid a provider. The balance is counted from it.</p>}
          onClose={() => setForm("")}
        >
          <label className="ops-field">
            <span>Provider</span>
            <select
              className="input"
              value={provider}
              onChange={(e) => setProvider(e.target.value)}
            >
              {PROVIDERS.map((p) => (
                <option key={p} value={p}>
                  {providerName(p)}
                </option>
              ))}
            </select>
          </label>
          <div className="ops-field-row">
            <label className="ops-field">
              <span>Amount before VAT</span>
              <input
                className="input"
                type="number"
                min="0"
                step="0.01"
                value={amount}
                onChange={(e) => setAmount(e.target.value)}
                placeholder="5.00"
              />
            </label>
            <label className="ops-field">
              <span>Currency</span>
              <select
                className="input"
                value={pay.currency}
                onChange={(e) => setPay({ ...pay, currency: e.target.value })}
              >
                <option>EUR</option>
                <option>USD</option>
              </select>
            </label>
            <label className="ops-field">
              <span>VAT %</span>
              <input
                className="input"
                type="number"
                min="0"
                max="50"
                step="0.5"
                value={pay.vat}
                onChange={(e) => setPay({ ...pay, vat: e.target.value })}
              />
            </label>
          </div>
          {pay.currency === "EUR" && (
            <label className="ops-field">
              <span>Dollars per 1 euro (from your bank statement)</span>
              <input
                className="input"
                type="number"
                min="0.5"
                max="2"
                step="0.0001"
                value={pay.rate}
                onChange={(e) => setPay({ ...pay, rate: e.target.value })}
              />
            </label>
          )}
          <label className="ops-field">
            <span>Paid to</span>
            <input
              className="input"
              value={pay.seller}
              onChange={(e) => setPay({ ...pay, seller: e.target.value })}
              placeholder="Nodion, or the provider itself"
            />
          </label>
          <p className="ops-sub">
            Total paid:{" "}
            <strong>
              {money((Number(amount) || 0) * (1 + (Number(pay.vat) || 0) / 100), pay.currency)}
            </strong>
          </p>
          <label className="ops-field">
            <span>Note (optional)</span>
            <input
              className="input"
              value={note}
              onChange={(e) => setNote(e.target.value)}
              placeholder="Card payment, invoice number"
            />
          </label>
          <div className="ops-actions">
            <button
              className="btn btn-primary"
              disabled={!(Number(amount) > 0) || (pay.currency === "EUR" && !pay.rate)}
              onClick={topup}
            >
              Add payment
            </button>
          </div>
        </Drawer>
      )}
      {form === "price" && (
        <Drawer title="Set a price by hand" onClose={() => setForm("")}>
          <p className="ops-sub">Per 1 million tokens. Cached input is optional.</p>
          <div className="ops-field-row">
            <label className="ops-field">
              <span>Sold by</span>
              <input
                className="input"
                value={price.seller}
                onChange={(e) => setPrice({ ...price, seller: e.target.value })}
                placeholder="Official, or Nodion (Verda)"
              />
            </label>
            <label className="ops-field">
              <span>Currency</span>
              <select
                className="input"
                value={price.currency}
                onChange={(e) => setPrice({ ...price, currency: e.target.value })}
              >
                <option>EUR</option>
                <option>USD</option>
              </select>
            </label>
            {price.currency === "EUR" && (
              <label className="ops-field">
                <span>Dollars per 1 euro</span>
                <input
                  className="input"
                  type="number"
                  min="0.5"
                  max="2"
                  step="0.0001"
                  value={price.rate}
                  onChange={(e) => setPrice({ ...price, rate: e.target.value })}
                />
              </label>
            )}
          </div>
          <div className="ops-field-row">
            <label className="ops-field">
              <span>Provider</span>
              <input
                className="input"
                value={price.provider}
                onChange={(e) => setPrice({ ...price, provider: e.target.value })}
              />
            </label>
            <label className="ops-field">
              <span>Model</span>
              <input
                className="input"
                value={price.model}
                onChange={(e) => setPrice({ ...price, model: e.target.value })}
                placeholder="gpt-5.4-nano"
              />
            </label>
          </div>
          <div className="ops-field-row">
            <label className="ops-field">
              <span>Input</span>
              <input
                className="input"
                type="number"
                min="0"
                step="0.001"
                value={price.input}
                onChange={(e) => setPrice({ ...price, input: e.target.value })}
              />
            </label>
            <label className="ops-field">
              <span>Output</span>
              <input
                className="input"
                type="number"
                min="0"
                step="0.001"
                value={price.output}
                onChange={(e) => setPrice({ ...price, output: e.target.value })}
              />
            </label>
            <label className="ops-field">
              <span>Cached input</span>
              <input
                className="input"
                type="number"
                min="0"
                step="0.001"
                value={price.cached}
                onChange={(e) => setPrice({ ...price, cached: e.target.value })}
              />
            </label>
            <label className="ops-field">
              <span>Embedding</span>
              <input
                className="input"
                type="number"
                min="0"
                step="0.001"
                value={price.embedding}
                onChange={(e) => setPrice({ ...price, embedding: e.target.value })}
                placeholder="Embedding models only"
              />
            </label>
          </div>
          <div className="ops-actions">
            <button
              className="btn btn-primary"
              disabled={!price.model.trim() || price.input === "" || price.output === ""}
              onClick={savePrice}
            >
              Save price
            </button>
          </div>
        </Drawer>
      )}

      {part === "credits" && <AdminCredits basePath={basePath} />}
    </div>
  );
}

export function AdminOps({ basePath, only }: { basePath: string; only?: Tab }) {
  const [tab, setTab] = useState<Tab>("health");
  const active = only ?? tab;
  const [showAll, setShowAll] = useState(false);
  const [health, setHealth] = useState<any>(null);
  const [billing, setBilling] = useState<any>(null);
  const [box, setBox] = useState<{ open_count: number; messages: any[] } | null>(null);
  const [log, setLog] = useState<any>(null);
  const [users, setUsers] = useState<any[]>([]);

  const [failed, setFailed] = useState<Partial<Record<Tab, boolean>>>({});

  // Each part loads on its own: a slow or failed one never blanks another.
  const load = useCallback(() => {
    if (!basePath) return;
    const get = <T,>(key: Tab, call: () => Promise<T>, set: (v: T) => void) => {
      if (only && only !== key) return;
      setFailed((f) => ({ ...f, [key]: false }));
      call()
        .then(set)
        .catch(() => setFailed((f) => ({ ...f, [key]: true })));
    };
    get("health", () => adminApi.healthReport(basePath), setHealth);
    get("billing", () => adminApi.billing(basePath), setBilling);
    get("inbox", () => adminApi.inbox(basePath, showAll ? "all" : "open"), setBox);
    get("log", () => adminApi.systemLog(basePath), setLog);
    get(
      "mail",
      () => adminApi.listUsers(basePath, 1, 200),
      (r) => setUsers(r.users || []),
    );
  }, [basePath, showAll, only]);

  useEffect(() => {
    load();
  }, [load]);

  const toggle = async (m: any) => {
    await adminApi.setInboxStatus(basePath, m.id, m.status === "open" ? "done" : "open");
    load();
  };

  // Mail and Announcements need nothing first.
  const loaded: Partial<Record<Tab, unknown>> = { health, billing, inbox: box, log };
  const waiting = active in loaded && !loaded[active];

  const worst =
    billing?.providers.find((p: any) => p.status === "empty") ||
    billing?.providers.find((p: any) => p.status === "low");
  const tabs: [Tab, string][] = [
    ["health", "Health"],
    ["billing", "AI billing"],
    ["inbox", `Inbox${box ? ` (${box.open_count})` : ""}`],
    ["mail", "Mail"],
    ["news", "Announcements"],
    ["log", "Logs"],
  ];

  return (
    <section
      className={only ? "ad-bare" : "card"}
      style={only ? undefined : { padding: "16px 20px", marginBottom: "var(--space-6)" }}
    >
      {!only && worst && (
        <p
          role="alert"
          style={{
            margin: "0 0 12px",
            padding: "8px 12px",
            borderRadius: 8,
            background: "var(--warning-bg)",
            border: "1px solid var(--warning-border)",
            color: "var(--warning)",
          }}
        >
          {worst.status === "empty"
            ? `${worst.provider} balance is empty. Recharge it, then record the payment under AI billing.`
            : `${worst.provider} balance is running low (${usd(worst.remaining_usd)} left). Time to recharge.`}
        </p>
      )}
      {!only && (
        <div
          style={{
            display: "flex",
            gap: 8,
            alignItems: "center",
            marginBottom: 12,
            flexWrap: "wrap",
          }}
        >
          {tabs.map(([t, label]) => (
            <button
              key={t}
              className={`btn ${tab === t ? "btn-primary" : "btn-ghost"}`}
              onClick={() => setTab(t)}
            >
              {label}
            </button>
          ))}
          <button className="btn btn-ghost" style={{ marginLeft: "auto" }} onClick={load}>
            Refresh
          </button>
        </div>
      )}

      {failed[active] ? (
        <p role="alert" className="ops-empty">
          Could not load this.{" "}
          <button className="btn btn-ghost btn-sm" onClick={load}>
            Retry
          </button>
        </p>
      ) : (
        waiting && <p className="ops-empty">Loading...</p>
      )}

      {active === "health" && health && <Health h={health} />}
      {active === "news" && <NewsTab basePath={basePath} />}
      {active === "mail" && <MailTab basePath={basePath} users={users} />}
      {active === "billing" && billing && (
        <Billing basePath={basePath} data={billing} reload={load} />
      )}

      {active === "inbox" && box && (
        <div>
          <div className="ops-toolbar">
            <label className="ad-switch">
              <input
                type="checkbox"
                checked={showAll}
                onChange={(e) => setShowAll(e.target.checked)}
              />{" "}
              Show done
            </label>
            <span className="ops-count">{box.open_count} open</span>
          </div>
          {box.messages.length ? (
            box.messages.map((m) => (
              <div
                key={m.id}
                className={`ops-card ops-msg ${m.status === "done" ? "is-done" : ""}`}
              >
                <div className="ops-msg-head">
                  <span className="ops-avatar" aria-hidden="true">
                    {(m.email || "?").slice(0, 1).toUpperCase()}
                  </span>
                  <span className="ops-who">
                    <strong>{m.email}</strong>
                    <small>{when(m.created_at)}</small>
                  </span>
                  <span className={`ops-chip k-${m.kind}`}>{KIND_LABEL[m.kind] || m.kind}</span>
                  <span className="ops-head-end">
                    {m.status === "done" && <span className="ops-chip">Done</span>}
                    <button className="btn btn-ghost" onClick={() => toggle(m)}>
                      {m.status === "open" ? "Mark done" : "Reopen"}
                    </button>
                  </span>
                </div>
                <div className="ops-bubble">{m.message}</div>
                {m.replies?.map((r: any, i: number) => (
                  <div key={i} className="ops-bubble is-reply">
                    <small>You replied {when(r.at)}</small>
                    {r.body}
                  </div>
                ))}
                <InboxActions basePath={basePath} m={m} reload={load} />
              </div>
            ))
          ) : (
            <div className="ops-empty">No open messages.</div>
          )}
        </div>
      )}

      {active === "log" && log && (
        <div>
          <h3 style={{ fontSize: 14, margin: "0 0 6px" }}>Job source alerts</h3>
          {log?.source_alerts.length ? (
            log.source_alerts.map((a: any, i: number) => (
              <div key={i} style={{ fontSize: 14, padding: "3px 0" }}>
                {a.day}: {SOURCE_LABEL[a.source] || a.source} {PROBLEM_LABEL[a.kind] || a.kind}
              </div>
            ))
          ) : (
            <p style={{ margin: 0, color: "var(--text-secondary)" }}>No alerts.</p>
          )}
          <h3 style={{ fontSize: 14, margin: "14px 0 6px" }}>
            Users whose last search had a problem
          </h3>
          {log?.failed_crawls.length ? (
            log.failed_crawls.map((f: any, i: number) => (
              <div key={i} style={{ fontSize: 14, padding: "3px 0" }}>
                {f.email} ({when(f.at)}):{" "}
                {f.errors
                  .map(
                    (e: any) =>
                      `${SOURCE_LABEL[e.source] || e.source} ${PROBLEM_LABEL[e.kind] || e.kind}`,
                  )
                  .join(", ")}
              </div>
            ))
          ) : (
            <p style={{ margin: 0, color: "var(--text-secondary)" }}>None.</p>
          )}
          <h3 style={{ fontSize: 14, margin: "14px 0 6px" }}>Admin actions</h3>
          {log?.audit.length ? (
            log.audit.map((a: any, i: number) => (
              <div key={i} style={{ fontSize: 14, padding: "3px 0" }}>
                {when(a.at)}: {a.detail}
              </div>
            ))
          ) : (
            <p style={{ margin: 0, color: "var(--text-secondary)" }}>Nothing yet.</p>
          )}
        </div>
      )}
    </section>
  );
}
