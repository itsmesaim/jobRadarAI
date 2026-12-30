import { useCallback, useEffect, useState } from "react";
import { toast } from "react-hot-toast";
import { adminApi } from "../api";
import { Drawer } from "./Drawer";
import { errText, when } from "./names";

export interface Plan {
  id: string;
  name: string;
  daily_credits: number;
  monthly_credits: number;
  searches: number;
  price_usd: number | null;
  users: number;
}
export interface PlansData {
  free: {
    free_daily_credits: number;
    free_monthly_credits: number;
    searches: number;
    users: number;
  };
  plans: Plan[];
  unlimited: { id: string; email: string; until: string | null; month_cost_usd: number }[];
  total_users: number;
  credit_cost_usd: number;
  pack_credits: number | null;
}
export interface Offer {
  id: string;
  name: string;
  kind: "credits" | "pack";
  amount: number;
  audience: string;
  code: string | null;
  starts_at: string;
  ends_at: string;
  max_people: number;
  claimed: number;
  stopped: boolean;
}

const usd = (n: number) => `$${n.toFixed(2)}`;
const plural = (n: number, one: string) => `${n.toLocaleString()} ${one}${n === 1 ? "" : "s"}`;
// The server sends UTC, sometimes without saying so.
const ms = (iso: string) => Date.parse(/Z|[+-]\d\d:\d\d$/.test(iso) ? iso : `${iso}Z`);

export function offerState(o: Offer, now = Date.now()): "live" | "planned" | "ended" {
  if (o.stopped || ms(o.ends_at) <= now) return "ended";
  return ms(o.starts_at) > now ? "planned" : "live";
}

/** The most an offer can cost us: every place taken and every credit spent. */
export function highestCost(
  o: { kind: string; amount: number; people: number },
  data: Pick<PlansData, "credit_cost_usd" | "pack_credits">,
): number | null {
  const credits = o.kind === "pack" ? data.pack_credits : 1;
  return credits == null ? null : o.amount * credits * o.people * data.credit_cost_usd;
}

/** Date to the value of a datetime-local field, in the admin's own time. */
const local = (d: Date) =>
  new Date(d.getTime() - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
const inHours = (h: number) => local(new Date(Date.now() + h * 3600000));
const midnight = () => {
  const d = new Date();
  d.setHours(23, 59, 0, 0);
  return local(d);
};

const START = {
  name: "",
  kind: "credits" as Offer["kind"],
  amount: "100",
  audience: "all",
  code: "",
  starts_at: "",
  ends_at: "",
  max_people: "100",
  message: "",
};
const IDEAS: { label: string; fill: () => Partial<typeof START> }[] = [
  {
    label: "Extra credits today",
    fill: () => ({
      name: "Extra credits today",
      amount: "100",
      ends_at: midnight(),
      message: "You have 100 extra AI credits. They end tonight.",
    }),
  },
  {
    label: "Free for 4 hours",
    fill: () => ({
      name: "4 free hours",
      amount: "200",
      ends_at: inHours(4),
      message: "The next 4 hours are on us, up to 200 credits.",
    }),
  },
  {
    label: "One free CV",
    fill: () => ({
      name: "A free tailored CV",
      kind: "pack",
      amount: "1",
      ends_at: inHours(72),
      message: "Your next tailored CV and cover letter is free. Use it in the next 3 days.",
    }),
  },
  {
    label: "Promo code",
    fill: () => ({
      name: "Promo code",
      code: "WELCOME",
      amount: "100",
      ends_at: inHours(24 * 30),
      message: "",
    }),
  },
];

function PlanForm({
  basePath,
  plan,
  free,
  onDone,
}: {
  basePath: string;
  plan: Plan | null;
  free?: PlansData["free"];
  onDone: () => void;
}) {
  const [f, setF] = useState({
    name: plan?.name ?? "",
    daily: String(free?.free_daily_credits ?? plan?.daily_credits ?? 500),
    monthly: String(free?.free_monthly_credits ?? plan?.monthly_credits ?? 10000),
    searches: String(plan?.searches ?? 10),
    price: plan?.price_usd == null ? "" : String(plan.price_usd),
  });
  const set = (k: keyof typeof f) => (e: React.ChangeEvent<HTMLInputElement>) =>
    setF({ ...f, [k]: e.target.value });
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    // Number("") is 0, and 0 would be no limit at all.
    if (!(Number(f.daily) >= 1 && Number(f.monthly) >= Number(f.daily))) {
      toast.error("Give at least 1 credit a day, and at least as many a month as a day.");
      return;
    }
    try {
      if (free) {
        const now = await adminApi.creditSettings(basePath);
        await adminApi.setCreditSettings(basePath, {
          margin_pct: now.margin_pct,
          credit_value_usd: now.credit_value_usd,
          free_daily_credits: Number(f.daily),
          free_monthly_credits: Number(f.monthly),
        });
      } else
        await adminApi.savePlan(basePath, plan?.id ?? null, {
          name: f.name,
          daily_credits: Number(f.daily),
          monthly_credits: Number(f.monthly),
          searches: Number(f.searches),
          price_usd: f.price === "" ? null : Number(f.price),
        });
      toast.success("Saved. It works from the next request.");
      onDone();
    } catch (err) {
      toast.error(errText(err));
    }
  };
  const remove = async () => {
    if (!plan || !window.confirm(`Delete the ${plan.name} plan?`)) return;
    try {
      await adminApi.deletePlan(basePath, plan.id);
      onDone();
    } catch (err) {
      toast.error(errText(err));
    }
  };
  return (
    <form onSubmit={save}>
      {!free && (
        <label className="ops-field">
          <span>Name users see</span>
          <input className="input" required maxLength={40} value={f.name} onChange={set("name")} />
        </label>
      )}
      <div className="ops-field-row">
        <label className="ops-field">
          <span>Credits per day</span>
          <input className="input" type="number" min={1} value={f.daily} onChange={set("daily")} />
        </label>
        <label className="ops-field">
          <span>Credits per month</span>
          <input
            className="input"
            type="number"
            min={1}
            value={f.monthly}
            onChange={set("monthly")}
          />
        </label>
      </div>
      {!free && (
        <div className="ops-field-row">
          <label className="ops-field">
            <span>Job searches per day</span>
            <input
              className="input"
              type="number"
              min={1}
              max={100}
              value={f.searches}
              onChange={set("searches")}
            />
          </label>
          <label className="ops-field">
            <span>Price a month, USD (for you)</span>
            <input
              className="input"
              type="number"
              min={0}
              step="0.01"
              value={f.price}
              onChange={set("price")}
            />
          </label>
        </div>
      )}
      <div className="ops-actions">
        <button className="btn btn-primary">Save</button>
        {plan && (
          <button type="button" className="btn btn-danger" onClick={remove}>
            Delete plan
          </button>
        )}
      </div>
    </form>
  );
}

function OfferForm({
  basePath,
  data,
  first,
  onDone,
}: {
  basePath: string;
  data: PlansData;
  first: Partial<typeof START>;
  onDone: () => void;
}) {
  const [f, setF] = useState({ ...START, ...first });
  const [busy, setBusy] = useState(false);
  const set =
    (k: keyof typeof f) =>
    (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement>) =>
      setF({ ...f, [k]: e.target.value });
  const cost = highestCost(
    { kind: f.kind, amount: Number(f.amount), people: Number(f.max_people) },
    data,
  );
  const save = async (e: React.FormEvent) => {
    e.preventDefault();
    setBusy(true);
    try {
      await adminApi.createPromo(basePath, {
        name: f.name,
        kind: f.kind,
        amount: Number(f.amount),
        audience: f.audience,
        code: f.code || null,
        starts_at: (f.starts_at ? new Date(f.starts_at) : new Date()).toISOString(),
        ends_at: new Date(f.ends_at).toISOString(),
        max_people: Number(f.max_people),
        message: f.audience === "all" ? f.message : "",
      });
      toast.success(f.starts_at ? "Offer planned" : "Offer is live");
      onDone();
    } catch (err) {
      toast.error(errText(err));
    } finally {
      setBusy(false);
    }
  };
  return (
    <form onSubmit={save}>
      <label className="ops-field">
        <span>Name</span>
        <input className="input" required maxLength={60} value={f.name} onChange={set("name")} />
      </label>
      <div className="ops-field-row">
        <label className="ops-field">
          <span>What people get</span>
          <select className="input" value={f.kind} onChange={set("kind")}>
            <option value="credits">Extra credits</option>
            <option value="pack">Free tailored CV</option>
          </select>
        </label>
        <label className="ops-field">
          <span>{f.kind === "pack" ? "CVs for each person" : "Credits for each person"}</span>
          <input
            className="input"
            type="number"
            min={1}
            required
            value={f.amount}
            onChange={set("amount")}
          />
        </label>
      </div>
      <div className="ops-field-row">
        <label className="ops-field">
          <span>Who gets it</span>
          <select className="input" value={f.audience} onChange={set("audience")}>
            <option value="all">Everybody</option>
            <option value="free">Free tier only</option>
            {data.plans.map((p) => (
              <option key={p.id} value={p.id}>
                {p.name} plan only
              </option>
            ))}
          </select>
        </label>
        <label className="ops-field">
          <span>Code (empty: they get it by itself)</span>
          <input
            className="input"
            maxLength={40}
            value={f.code}
            onChange={set("code")}
            placeholder="No code"
          />
        </label>
      </div>
      <div className="ops-field-row">
        <label className="ops-field">
          <span>Starts (empty: now)</span>
          <input
            className="input"
            type="datetime-local"
            value={f.starts_at}
            onChange={set("starts_at")}
          />
        </label>
        <label className="ops-field">
          <span>Ends</span>
          <input
            className="input"
            type="datetime-local"
            required
            value={f.ends_at}
            onChange={set("ends_at")}
          />
        </label>
      </div>
      <label className="ops-field">
        <span>Stop after this many people</span>
        <input
          className="input"
          type="number"
          min={1}
          required
          value={f.max_people}
          onChange={set("max_people")}
        />
      </label>
      {f.audience === "all" && (
        <label className="ops-field">
          <span>Message in the bar users see (empty: no bar)</span>
          <textarea
            className="input"
            rows={2}
            maxLength={600}
            value={f.message}
            onChange={set("message")}
          />
        </label>
      )}
      <p className="ad-note" role="status">
        {cost == null
          ? "Set a default model for CVs to see what this can cost."
          : `Costs you at most ${usd(cost)} in AI. Credits nobody used by the end are gone.`}
      </p>
      <div className="ops-actions" style={{ marginTop: 16 }}>
        <button className="btn btn-primary" disabled={busy}>
          {f.starts_at ? "Plan the offer" : "Start the offer"}
        </button>
      </div>
    </form>
  );
}

export function PlansPage({ basePath }: { basePath: string }) {
  const [data, setData] = useState<PlansData | null>(null);
  const [offers, setOffers] = useState<Offer[]>([]);
  const [failed, setFailed] = useState(false);
  const [plan, setPlan] = useState<Plan | "free" | "new" | null>(null);
  const [offer, setOffer] = useState<Partial<typeof START> | null>(null);

  const load = useCallback(async () => {
    try {
      const [p, o] = await Promise.all([adminApi.plans(basePath), adminApi.promos(basePath)]);
      setData(p);
      setOffers(o.promos);
      setFailed(false);
    } catch {
      setFailed(true);
    }
  }, [basePath]);
  useEffect(() => {
    load();
  }, [load]);
  const done = () => {
    setPlan(null);
    setOffer(null);
    load();
  };
  const stop = async (o: Offer) => {
    if (!window.confirm(`End "${o.name}" now? People lose what they did not use yet.`)) return;
    try {
      await adminApi.stopPromo(basePath, o.id);
      toast.success("Offer ended");
      load();
    } catch (e) {
      toast.error(errText(e));
    }
  };

  if (failed)
    return (
      <p className="ad-empty" role="alert">
        Could not load the plans.{" "}
        <button className="ad-link" onClick={load}>
          Retry
        </button>
      </p>
    );
  if (!data) return <p className="ad-empty">Loading...</p>;
  const audience = (id: string) =>
    id === "all"
      ? "Everybody"
      : id === "free"
        ? "Free tier"
        : `${data.plans.find((p) => p.id === id)?.name ?? "Deleted"} plan`;
  const monthCost = (credits: number) => usd(credits * data.credit_cost_usd);

  return (
    <div className="ad-stack">
      <section className="ad-panel">
        <header className="ad-panel-h">
          <h2>Offers</h2>
          <span className="ad-filters">
            {IDEAS.map((i) => (
              <button key={i.label} className="ad-btn" onClick={() => setOffer(i.fill())}>
                {i.label}
              </button>
            ))}
            <button className="btn btn-primary" onClick={() => setOffer({})}>
              New offer
            </button>
          </span>
        </header>
        {offers.length === 0 ? (
          <p className="ad-empty">
            No offers yet. Start from one of the ideas above and change what you like.
          </p>
        ) : (
          <div className="ad-scroll">
            <table className="ad-table">
              <thead>
                <tr>
                  <th>Offer</th>
                  <th>Each person gets</th>
                  <th>Who</th>
                  <th>When</th>
                  <th>Taken</th>
                  <th className="is-num">Costs at most</th>
                  <th aria-label="Actions" />
                </tr>
              </thead>
              <tbody>
                {offers.map((o) => {
                  const state = offerState(o);
                  const cost = highestCost({ ...o, people: o.max_people }, data);
                  return (
                    <tr key={o.id} className={state === "ended" ? "is-past" : ""}>
                      <td>
                        <strong>{o.name}</strong>
                        {o.code && (
                          <div className="ad-muted">
                            Code <code>{o.code}</code>
                          </div>
                        )}
                      </td>
                      <td>{plural(o.amount, o.kind === "pack" ? "free CV" : "credit")}</td>
                      <td>{audience(o.audience)}</td>
                      <td>
                        {state === "live" ? (
                          <span className="usr-status is-full">Live</span>
                        ) : state === "planned" ? (
                          `Starts ${when(o.starts_at)}`
                        ) : (
                          "Ended"
                        )}
                        {state !== "ended" && (
                          <div className="ad-muted">until {when(o.ends_at)}</div>
                        )}
                      </td>
                      <td>
                        {o.claimed.toLocaleString()} of {o.max_people.toLocaleString()}
                      </td>
                      <td className="is-num">{cost == null ? "Unknown" : usd(cost)}</td>
                      <td className="is-num">
                        {state !== "ended" && (
                          <button className="ad-btn ad-btn-sm" onClick={() => stop(o)}>
                            End now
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
      </section>

      <section className="ad-panel">
        <header className="ad-panel-h">
          <h2>Plans</h2>
          <button className="btn btn-primary" onClick={() => setPlan("new")}>
            Add a plan
          </button>
        </header>
        <div className="ad-scroll">
          <table className="ad-table">
            <thead>
              <tr>
                <th>Plan</th>
                <th className="is-num">Credits a day</th>
                <th className="is-num">Credits a month</th>
                <th className="is-num">Searches a day</th>
                <th className="is-num">You charge</th>
                <th className="is-num">Costs you at most</th>
                <th className="is-num">Users</th>
                <th aria-label="Actions" />
              </tr>
            </thead>
            <tbody>
              <tr>
                <td>
                  <strong>Free tier</strong>
                  <div className="ad-muted">Everybody without a plan</div>
                </td>
                <td className="is-num">{data.free.free_daily_credits.toLocaleString()}</td>
                <td className="is-num">{data.free.free_monthly_credits.toLocaleString()}</td>
                <td className="is-num">{data.free.searches}</td>
                <td className="is-num">$0.00</td>
                <td className="is-num">{monthCost(data.free.free_monthly_credits)} a month</td>
                <td className="is-num">{data.free.users}</td>
                <td className="is-num">
                  <button className="ad-btn ad-btn-sm" onClick={() => setPlan("free")}>
                    Edit
                  </button>
                </td>
              </tr>
              {data.plans.map((p) => {
                const loses =
                  p.price_usd != null && p.monthly_credits * data.credit_cost_usd > p.price_usd;
                return (
                  <tr key={p.id}>
                    <td>
                      <strong>{p.name}</strong>
                    </td>
                    <td className="is-num">{p.daily_credits.toLocaleString()}</td>
                    <td className="is-num">{p.monthly_credits.toLocaleString()}</td>
                    <td className="is-num">{p.searches}</td>
                    <td className="is-num">{p.price_usd == null ? "Not set" : usd(p.price_usd)}</td>
                    <td className={`is-num${loses ? " is-bad" : ""}`}>
                      {monthCost(p.monthly_credits)} a month
                      {loses && <div>More than you charge</div>}
                    </td>
                    <td className="is-num">{p.users}</td>
                    <td className="is-num">
                      <button
                        className="ad-btn ad-btn-sm"
                        onClick={() => setPlan(p)}
                        aria-label={`Edit ${p.name}`}
                      >
                        Edit
                      </button>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
        <p className="ad-muted" style={{ marginTop: 10 }}>
          Put someone on a plan under <a href="#users">Users</a>. The cost is for one person who
          spends every credit.
        </p>
      </section>

      <section className="ad-panel">
        <header className="ad-panel-h">
          <h2>Accounts without a limit</h2>
          <span>Only you can give this, one account at a time</span>
        </header>
        {data.unlimited.length === 0 ? (
          <p className="ad-empty">None. Every user has a limit.</p>
        ) : (
          data.unlimited.map((u) => (
            <div key={u.id} className="ad-row">
              <span>
                {u.email}
                <span className="ad-muted">
                  {" "}
                  {u.until ? `until ${when(u.until)}` : "no end date"}
                </span>
              </span>
              <span>{usd(u.month_cost_usd)} of AI this month</span>
            </div>
          ))
        )}
      </section>

      {plan && (
        <Drawer
          title={plan === "new" ? "Add a plan" : plan === "free" ? "Free tier" : plan.name}
          sub={
            <p>
              {plan === "free"
                ? "What everybody without a plan gets."
                : "A change reaches everybody on the plan."}
            </p>
          }
          onClose={() => setPlan(null)}
        >
          <PlanForm
            basePath={basePath}
            plan={typeof plan === "object" ? plan : null}
            free={plan === "free" ? data.free : undefined}
            onDone={done}
          />
        </Drawer>
      )}
      {offer && (
        <Drawer
          title="New offer"
          sub={<p>Offer credits are used before the daily ones.</p>}
          onClose={() => setOffer(null)}
        >
          <OfferForm basePath={basePath} data={data} first={offer} onDone={done} />
        </Drawer>
      )}
    </div>
  );
}
