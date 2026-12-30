import { useCallback, useEffect, useState } from "react";
import { toast } from "react-hot-toast";
import { adminApi } from "../api";
import { providerName } from "../admin/names";

const errText = (e: any) => {
  const d = e?.response?.data?.detail;
  return typeof d === "string" ? d : "Something went wrong";
};
const usd = (n: number | null | undefined, d = 4) => (n == null ? "-" : `$${n.toFixed(d)}`);
const pct = (n: number | null) => (n == null ? "" : `${n > 0 ? "+" : ""}${n}%`);

type Suggestions = Awaited<ReturnType<typeof adminApi.priceSuggestions>>;
type Report = Awaited<ReturnType<typeof adminApi.creditReport>>;

/** Credit value and margin, suggested prices (admin approves each), and cost vs credits report. */
export function AdminCredits({
  basePath,
  part = "credits",
  prices = [],
  onSetPrice,
}: {
  basePath: string;
  part?: "credits" | "prices";
  prices?: any[];
  onSetPrice?: () => void;
}) {
  const [margin, setMargin] = useState("");
  const [value, setValue] = useState("");
  const [sug, setSug] = useState<Suggestions | null>(null);
  const [fetching, setFetching] = useState(false);
  const [days, setDays] = useState<7 | 30>(7);
  const [report, setReport] = useState<Report | null>(null);
  const [history, setHistory] = useState<{ key: string; rows: Record<string, any>[] } | null>(null);

  const load = useCallback(async () => {
    try {
      const cs = await adminApi.creditSettings(basePath);
      setMargin(String(cs.margin_pct));
      setValue(String(cs.credit_value_usd));
      setSug(await adminApi.priceSuggestions(basePath));
    } catch {
      /* non-fatal */
    }
  }, [basePath]);
  useEffect(() => {
    load();
  }, [load]);
  useEffect(() => {
    adminApi
      .creditReport(basePath, days)
      .then(setReport)
      .catch(() => setReport(null));
  }, [basePath, days]);

  const save = async () => {
    try {
      await adminApi.setCreditSettings(basePath, {
        margin_pct: Number(margin),
        credit_value_usd: Number(value),
      });
      toast.success("Saved. New charges use these numbers; old records keep theirs.");
    } catch (e) {
      toast.error(errText(e));
    }
  };
  const fetchPrices = async () => {
    setFetching(true);
    try {
      const r = await adminApi.refreshPriceSuggestions(basePath);
      if (!r.ok) toast.error(r.error || "The price source could not be reached.");
      setSug(await adminApi.priceSuggestions(basePath));
    } catch (e) {
      toast.error(errText(e));
    } finally {
      setFetching(false);
    }
  };
  const apply = async (provider: string, model: string) => {
    try {
      await adminApi.applyPriceSuggestion(basePath, provider, model);
      toast.success(`Price for ${model} updated`);
      setSug(await adminApi.priceSuggestions(basePath));
    } catch (e) {
      toast.error(errText(e));
    }
  };
  const showHistory = async (provider: string, model: string) => {
    const key = `${provider}/${model}`;
    if (history?.key === key) return setHistory(null);
    try {
      setHistory({ key, rows: (await adminApi.priceHistory(basePath, provider, model)).history });
    } catch (e) {
      toast.error(errText(e));
    }
  };

  const m = Number(margin) || 0;
  const v = Number(value) || 0;
  const exampleCredits = v > 0 ? Math.ceil((0.01 * (1 + m / 100)) / v) : null;
  // A model can have a price without being in the list any more, and the other way round.
  const priceOf = (r: { provider: string; model: string }) =>
    prices.find((p) => p.provider === r.provider && p.model === r.model);
  const listed = sug?.rows || [];
  const priceRows = [
    ...listed,
    ...prices
      .filter((p) => !listed.some((r) => r.provider === p.provider && r.model === p.model))
      .map((p) => ({ provider: p.provider, model: p.model, stored: p, suggested: null })),
  ] as typeof listed;
  if (part === "prices")
    return (
      <section className="ops-card bill-wide">
        <div className="ops-toolbar">
          <h3 style={{ margin: 0 }}>Model prices, USD per 1M tokens</h3>
          <button
            className="btn btn-secondary"
            disabled={fetching}
            onClick={fetchPrices}
            style={{ marginLeft: "auto" }}
          >
            {fetching ? "Fetching..." : "Fetch suggested prices"}
          </button>
          <button className="btn btn-secondary" onClick={onSetPrice}>
            Set a price by hand
          </button>
        </div>
        <p className="ops-sub">
          {sug?.label} One CV pack is about 23,000 tokens in and 6,000 out. Nothing changes until
          you approve a row.
          {sug?.fetched_at ? ` Last fetched ${new Date(sug.fetched_at).toLocaleString()}.` : ""}
        </p>
        {sug?.error && <p style={{ color: "var(--danger)", fontSize: 13 }}>{sug.error}</p>}
        {priceRows.length === 0 ? (
          <div className="ops-empty">
            No models yet. Add one under AI models, then set its price.
          </div>
        ) : (
          <div style={{ overflowX: "auto" }}>
            <table className="ad-table">
              <thead>
                <tr>
                  <th>Model</th>
                  <th className="is-num">Your price, in / out</th>
                  <th className="is-num">One CV pack</th>
                  <th>Sold by</th>
                  <th className="is-num">Suggested</th>
                  <th>Change</th>
                  <th></th>
                </tr>
              </thead>
              <tbody>
                {priceRows.map((r) => {
                  const price = priceOf(r);
                  const changed = !!(r.input_diff_pct || r.output_diff_pct);
                  return (
                    <tr key={`${r.provider}|${r.model}`}>
                      <td>
                        <strong>{r.model}</strong>{" "}
                        <span className="ad-muted">{providerName(r.provider)}</span>
                      </td>
                      <td className={`is-num${r.stored ? "" : " is-bad"}`}>
                        {r.stored
                          ? `${usd(r.stored.input_per_m, 3)} / ${usd(r.stored.output_per_m, 3)}`
                          : "No price"}
                      </td>
                      <td className="is-num">
                        {r.stored &&
                          usd(
                            (r.stored.input_per_m * 23000 + r.stored.output_per_m * 6000) / 1e6,
                            4,
                          )}
                      </td>
                      <td>{price?.seller}</td>
                      <td className="is-num">
                        {r.suggested ? (
                          `${usd(r.suggested.input_per_m, 3)} / ${usd(r.suggested.output_per_m, 3)}`
                        ) : (
                          <span className="ad-muted">Not listed</span>
                        )}
                      </td>
                      <td>
                        {changed ? (
                          <span className="ops-chip k-downtime">
                            {[pct(r.input_diff_pct), pct(r.output_diff_pct)]
                              .filter(Boolean)
                              .join(" / ")}
                          </span>
                        ) : r.suggested && r.stored ? (
                          <span className="ops-chip k-feature">matches</span>
                        ) : null}
                      </td>
                      <td style={{ whiteSpace: "nowrap", textAlign: "right" }}>
                        {r.suggested && (!r.stored || changed) && (
                          <button
                            className="ad-btn ad-btn-sm"
                            onClick={() => apply(r.provider, r.model)}
                          >
                            Approve
                          </button>
                        )}
                        {r.stored && (
                          <button
                            className="ad-btn ad-btn-sm"
                            onClick={() => showHistory(r.provider, r.model)}
                          >
                            History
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
        {history && (
          <div className="ops-pre" style={{ marginTop: 10 }}>
            <strong>{history.key}</strong>
            {history.rows.length === 0 && <div>No changes recorded yet.</div>}
            {history.rows.map((h, i) => (
              <div key={i}>
                {new Date(h.recorded_at).toLocaleString()}: {usd(h.input_per_m, 3)} in,{" "}
                {usd(h.output_per_m, 3)} out ({h.source})
              </div>
            ))}
          </div>
        )}
      </section>
    );
  return (
    <>
      <section className="ops-card bill-wide">
        <h3>Credit pricing</h3>
        <p className="ops-sub">
          credits = cost x (1 + margin) / credit value, at least 1 per model call. New charges use
          these numbers; old records keep theirs.
        </p>
        <div className="ops-field-row">
          <label className="ops-field">
            <span>Margin (%)</span>
            <input
              className="input"
              type="number"
              min="0"
              value={margin}
              onChange={(e) => setMargin(e.target.value)}
            />
          </label>
          <label className="ops-field">
            <span>1 credit = USD</span>
            <input
              className="input"
              type="number"
              min="0"
              step="0.0001"
              value={value}
              onChange={(e) => setValue(e.target.value)}
            />
          </label>
        </div>
        <div className="ops-actions">
          <button className="btn btn-primary" onClick={save}>
            Save pricing
          </button>
          {exampleCredits != null && (
            <span className="ops-sub" style={{ margin: 0 }}>
              Example: a call that costs us $0.01 is charged {exampleCredits} credits.
            </span>
          )}
        </div>
      </section>

      <section className="ops-card bill-wide">
        <div className="ops-toolbar">
          <h3 style={{ margin: 0 }}>Cost vs credits charged</h3>
          <div className="ops-seg" style={{ margin: "0 0 0 auto" }}>
            {([7, 30] as const).map((d) => (
              <button
                key={d}
                type="button"
                className={days === d ? "is-on" : ""}
                onClick={() => setDays(d)}
              >
                {d} days
              </button>
            ))}
          </div>
        </div>
        {report && report.below_cost_models.length > 0 && (
          <div className="ops-banner k-downtime" role="alert" style={{ marginBottom: 12 }}>
            <div>
              <strong>Selling below cost</strong>
              <p>{report.below_cost_models.join(", ")}. Raise the margin or the credit value.</p>
            </div>
          </div>
        )}
        {report && report.models.length === 0 ? (
          <div className="ops-empty">No AI usage in this period.</div>
        ) : (
          <div style={{ overflowX: "auto" }}>
            <table className="ad-table">
              <thead>
                <tr>
                  <th>Model</th>
                  <th className="is-num">Calls</th>
                  <th className="is-num">Our cost</th>
                  <th className="is-num">Credits charged</th>
                  <th className="is-num">Worth</th>
                  <th className="is-num">Net</th>
                  <th className="is-num">Absorbed</th>
                </tr>
              </thead>
              <tbody>
                {(report?.models || []).map((x) => (
                  <tr
                    key={`${x.provider}|${x.model}`}
                    style={{ color: x.below_cost ? "var(--danger)" : undefined }}
                  >
                    <td>
                      <strong>{x.model}</strong>{" "}
                      <span className="ad-muted">{providerName(x.provider)}</span>
                      {x.unpriced_calls > 0 && (
                        <b> no price: {x.unpriced_calls} calls at the safe rate</b>
                      )}
                    </td>
                    <td className="is-num">{x.calls}</td>
                    <td className="is-num">{usd(x.cost_usd)}</td>
                    <td className="is-num">{x.credits_charged}</td>
                    <td className="is-num">{usd(x.credits_value_usd)}</td>
                    <td
                      style={{
                        fontWeight: 600,
                        color: x.net_usd < 0 ? "var(--danger)" : "var(--success)",
                      }}
                    >
                      {usd(x.net_usd)}
                    </td>
                    <td className="is-num">{x.credits_absorbed}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </section>
    </>
  );
}
