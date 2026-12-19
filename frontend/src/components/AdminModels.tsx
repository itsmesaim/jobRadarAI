import { useCallback, useEffect, useRef, useState } from "react";
import toast from "react-hot-toast";
import { adminApi } from "../api";
import type { AiProviderStatus, ModelPurpose } from "../types";
import {
  USES,
  groupModels,
  patchFor,
  stateOf,
  type ModelRow,
  type UseState,
} from "../utils/modelRows";

const PROVIDERS = ["openai", "anthropic", "mistral", "deepseek", "xai", "ollama"];
const EMPTY = { provider: "", model: "", label: "", input: "", output: "" };
type Price = { input: string; output: string; cached: number | null; saved: boolean };

const errText = (e: any, fallback: string) => e?.response?.data?.detail || fallback;

function ProviderFields(props: {
  summary: string;
  providers: AiProviderStatus[];
  initial: (p: AiProviderStatus) => string;
  save: (p: AiProviderStatus, value: string) => Promise<unknown>;
  input: React.InputHTMLAttributes<HTMLInputElement>;
  help?: string;
  onSaved: () => void;
}) {
  const [draft, setDraft] = useState<Record<string, string>>({});
  const save = async (p: AiProviderStatus) => {
    try {
      await props.save(p, draft[p.provider]);
      toast.success("Saved");
      setDraft(({ [p.provider]: _gone, ...rest }) => rest);
      props.onSaved();
    } catch (e) {
      toast.error(errText(e, "Could not save"));
    }
  };
  return (
    <div className="mdl-notes">
      <span className="ops-label">{props.summary}</span>
      {props.providers.map((p) => (
        <div key={p.provider} className="mdl-note-row">
          <span>{p.provider}</span>
          <input
            className="input"
            aria-label={`${p.provider} ${props.summary}`}
            {...props.input}
            value={draft[p.provider] ?? props.initial(p)}
            onChange={(e) => setDraft((d) => ({ ...d, [p.provider]: e.target.value }))}
          />
          <button
            type="button"
            className="btn btn-ghost"
            disabled={draft[p.provider] === undefined}
            onClick={() => save(p)}
          >
            Save
          </button>
        </div>
      ))}
      {props.help && <p className="ops-sub">{props.help}</p>}
    </div>
  );
}

export function AdminModels({ basePath }: { basePath: string }) {
  const [rows, setRows] = useState<ModelRow[]>([]);
  const [providers, setProviders] = useState<AiProviderStatus[]>([]);
  const [form, setForm] = useState(EMPTY);
  const [uses, setUses] = useState<ModelPurpose[]>(["rating"]);
  const [editing, setEditing] = useState<ModelRow | null>(null);
  // The price as the server has it, so an untouched price is never written back.
  const [known, setKnown] = useState<Price | null>(null);
  const [priceNote, setPriceNote] = useState("");
  const [busy, setBusy] = useState("");
  const [testOut, setTestOut] = useState<{ label: string; r: any } | null>(null);

  const reload = useCallback(async () => {
    if (!basePath) return;
    try {
      const lists = await Promise.all(USES.map((u) => adminApi.listAiModels(basePath, u.id)));
      setRows(groupModels(lists.flatMap((l) => l.models || [])));
      setProviders((await adminApi.listAiProviders(basePath)).providers || []);
    } catch {
      toast.error("Could not load the models");
    }
  }, [basePath]);
  useEffect(() => {
    reload();
  }, [reload]);

  const reset = () => {
    setForm(EMPTY);
    setUses(["rating"]);
    setEditing(null);
    setKnown(null);
    setPriceNote("");
    lookedUp.current = "";
  };

  // Looked up once per model, so tabbing back through the fields keeps a typed price.
  const lookedUp = useRef("");
  const fillPrice = async () => {
    const model = form.model.trim();
    const key = `${form.provider}|${model}`;
    if (!form.provider || !model || key === lookedUp.current) return;
    lookedUp.current = key;
    try {
      const r = await adminApi.priceLookup(basePath, form.provider, model);
      const found = r.price && {
        input: String(Number(r.price.input_per_m.toFixed(4))),
        output: String(Number(r.price.output_per_m.toFixed(4))),
        cached: r.price.cached_input_per_m,
        saved: r.source === "saved",
      };
      setKnown(found);
      setForm((f) => ({ ...f, input: found?.input ?? "", output: found?.output ?? "" }));
      setPriceNote(
        !found
          ? "No price found. Type it from the provider's price page."
          : r.source === "saved"
            ? "Saved price."
            : "Unverified suggestion. Check the provider's price page.",
      );
    } catch {
      setPriceNote("Could not look up the price. Type it by hand.");
    }
  };

  const savePrice = async () => {
    if (known?.saved && known.input === form.input && known.output === form.output) return;
    await adminApi.billingPrice(basePath, {
      provider: form.provider,
      model: form.model.trim(),
      input_per_m: Number(form.input),
      output_per_m: Number(form.output),
      cached_input_per_m: known?.cached ?? null,
      currency: "USD",
    });
  };

  const submit = async (ev: React.FormEvent) => {
    ev.preventDefault();
    const model = form.model.trim();
    const label = form.label.trim() || model;
    setBusy("form");
    try {
      await savePrice();
      if (editing) {
        for (const e of Object.values(editing.uses))
          await adminApi.updateAiModelEntry(basePath, e.id, {
            provider: form.provider,
            model,
            label,
          });
        toast.success("Saved");
      } else {
        const failed: string[] = [];
        for (const purpose of uses) {
          try {
            await adminApi.addAiModel(basePath, {
              provider: form.provider,
              model,
              label,
              purpose,
            });
          } catch (e) {
            const name = USES.find((u) => u.id === purpose)!.label;
            failed.push(`${name}: ${errText(e, "not added")}`);
          }
        }
        if (failed.length) throw new Error(failed.join("\n"));
        toast.success("Model tested and added");
      }
      reset();
    } catch (e: any) {
      toast.error(errText(e, e?.message || "Could not save"));
    } finally {
      setBusy("");
      reload();
    }
  };

  const setUse = async (row: ModelRow, purpose: ModelPurpose, state: UseState) => {
    setBusy(row.key);
    try {
      let entry = row.uses[purpose];
      if (state === "none") {
        if (entry) await adminApi.deleteAiModelEntry(basePath, entry.id);
      } else {
        const isNew = !entry;
        entry ??= await adminApi.addAiModel(basePath, {
          provider: row.provider,
          model: row.model,
          label: row.label,
          purpose,
        });
        if (!(isNew && state === "on"))
          await adminApi.updateAiModelEntry(basePath, entry.id, patchFor(state));
      }
    } catch (e) {
      toast.error(errText(e, "Could not change the model"));
    } finally {
      setBusy("");
      reload();
    }
  };

  const test = async (row: ModelRow) => {
    setBusy(row.key);
    try {
      const r = await adminApi.testAiModel(basePath, { provider: row.provider, model: row.model });
      setTestOut({ label: row.label, r });
    } catch {
      toast.error("Could not run the test");
    } finally {
      setBusy("");
    }
  };

  const edit = (row: ModelRow) => {
    const p = row.price?.priced
      ? {
          input: String(Number((row.price.input_per_m ?? 0).toFixed(4))),
          output: String(Number((row.price.output_per_m ?? 0).toFixed(4))),
          cached: row.price.cached_input_per_m ?? null,
          saved: true,
        }
      : null;
    setEditing(row);
    setKnown(p);
    setPriceNote("");
    lookedUp.current = row.key;
    setForm({
      provider: row.provider,
      model: row.model,
      label: row.label,
      input: p?.input ?? "",
      output: p?.output ?? "",
    });
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  const remove = async (row: ModelRow) => {
    if (!window.confirm(`Remove ${row.label} from every use?`)) return;
    for (const e of Object.values(row.uses))
      await adminApi.deleteAiModelEntry(basePath, e.id).catch(() => toast.error("Not removed"));
    reload();
  };

  const toggleProvider = async (p: AiProviderStatus) => {
    try {
      await adminApi.setAiProvider(basePath, p.provider, !p.enabled);
      reload();
    } catch (e) {
      toast.error(errText(e, "Could not change the provider"));
    }
  };

  const field = (name: keyof typeof EMPTY) => ({
    className: "input",
    value: form[name],
    onChange: (e: React.ChangeEvent<HTMLInputElement | HTMLSelectElement>) =>
      setForm((f) => ({ ...f, [name]: e.target.value })),
  });
  const priceField = { type: "number", min: 0, step: "any", required: true } as const;

  return (
    <>
      <form className="ops-card" onSubmit={submit}>
        <h3>{editing ? `Edit ${editing.label}` : "Add a model"}</h3>
        <p className="ops-sub">Prices are in USD per 1 million tokens.</p>
        <div className="ops-field-row">
          <label className="ops-field">
            <span>Provider</span>
            <select {...field("provider")} required onBlur={fillPrice}>
              <option value="">Pick one</option>
              {PROVIDERS.map((p) => (
                <option key={p}>{p}</option>
              ))}
            </select>
          </label>
          <label className="ops-field">
            <span>Model id</span>
            <input {...field("model")} required onBlur={fillPrice} placeholder="gpt-5.4-nano" />
          </label>
          <label className="ops-field">
            <span>Label shown to users</span>
            <input {...field("label")} placeholder="Same as model id" />
          </label>
        </div>
        <div className="ops-field-row">
          <label className="ops-field">
            <span>Input price</span>
            <input {...field("input")} {...priceField} />
          </label>
          <label className="ops-field">
            <span>Output price</span>
            <input {...field("output")} {...priceField} />
          </label>
        </div>
        {priceNote && <p className="ops-sub">{priceNote}</p>}
        {!editing && (
          <fieldset className="mdl-uses">
            <legend className="ops-label">Use it for</legend>
            {USES.map((u) => (
              <label key={u.id}>
                <input
                  type="checkbox"
                  checked={uses.includes(u.id)}
                  onChange={(e) =>
                    setUses((s) => (e.target.checked ? [...s, u.id] : s.filter((x) => x !== u.id)))
                  }
                />
                {u.label}
              </label>
            ))}
          </fieldset>
        )}
        <div className="ops-actions">
          <button className="btn btn-primary" disabled={!!busy || (!editing && !uses.length)}>
            {busy === "form" ? "Testing..." : editing ? "Save" : "Test and add"}
          </button>
          {editing && (
            <button type="button" className="btn btn-ghost" onClick={reset}>
              Cancel
            </button>
          )}
        </div>
      </form>

      {testOut && (
        <div className="ops-card" role="status">
          <h3>
            Test of {testOut.label} {testOut.r.ok ? "worked" : "failed"}
            {testOut.r.received?.ms != null ? ` (${testOut.r.received.ms} ms)` : ""}
          </h3>
          <pre className="ops-pre">
            {testOut.r.ok
              ? testOut.r.received?.text || "(empty answer)"
              : testOut.r.received?.error || testOut.r.error}
          </pre>
          <button type="button" className="btn btn-ghost" onClick={() => setTestOut(null)}>
            Close
          </button>
        </div>
      )}

      <div className="mdl-list" style={{ marginTop: 16 }}>
        {rows.length === 0 && <div className="ops-empty">No models yet. Add one above.</div>}
        {rows.map((row) => (
          <div key={row.key} className="mdl-card">
            <div className="mdl-main">
              <div className="mdl-title">
                <strong>{row.label}</strong>
                <span className="ops-chip">{row.provider}</span>
              </div>
              <div className="mdl-sub">
                <code>{row.model}</code>
                <span className={row.price?.priced ? "" : "mdl-noprice"}>
                  {row.price?.priced
                    ? `$${Number((row.price.input_per_m ?? 0).toFixed(4))} in / $${Number((row.price.output_per_m ?? 0).toFixed(4))} out`
                    : "No price set"}
                </span>
              </div>
            </div>
            <div className="mdl-actions">
              <button
                type="button"
                className="btn btn-secondary"
                onClick={() => test(row)}
                disabled={!!busy}
              >
                Test
              </button>
              <button type="button" className="btn btn-ghost" onClick={() => edit(row)}>
                Edit
              </button>
              <button
                type="button"
                className="btn btn-ghost"
                onClick={() => remove(row)}
                disabled={!!busy}
              >
                Remove
              </button>
            </div>
            <div className="mdl-use-grid">
              {USES.map((u) => (
                <label key={u.id} className="ops-field">
                  <span>{u.label}</span>
                  <select
                    className="input"
                    value={stateOf(row.uses[u.id])}
                    disabled={!!busy}
                    onChange={(e) => setUse(row, u.id, e.target.value as UseState)}
                  >
                    <option value="none">Not used</option>
                    <option value="on">Users can pick</option>
                    <option value="default">Default</option>
                    <option value="backup">Backup</option>
                    <option value="off">Disabled</option>
                  </select>
                </label>
              ))}
            </div>
          </div>
        ))}
      </div>

      <div className="ops-card">
        <div className="mdl-providers">
          <span className="ops-label">Providers (keys stay in .env)</span>
          <div className="mdl-prov-row">
            {providers.map((p) => (
              <button
                key={p.provider}
                type="button"
                disabled={!p.has_key}
                onClick={() => toggleProvider(p)}
                className={`mdl-prov${!p.has_key ? " is-nokey" : p.enabled ? " is-on" : " is-off"}`}
                title={
                  !p.has_key
                    ? "No key in .env"
                    : p.enabled
                      ? "Click to switch off"
                      : "Click to switch on"
                }
              >
                <span className="ops-dot" aria-hidden="true" />
                {p.provider}
                <small>{!p.has_key ? "no key" : p.enabled ? "on" : "off"}</small>
              </button>
            ))}
          </div>
        </div>
        <details className="mdl-notes">
          <summary>Advanced</summary>
          <ProviderFields
            summary="Data note shown to users"
            providers={providers}
            initial={(p) => p.note ?? ""}
            save={(p, v) => adminApi.setAiProviderNote(basePath, p.provider, v)}
            input={{ maxLength: 160, placeholder: "No note" }}
            onSaved={reload}
          />
          <ProviderFields
            summary="Milliseconds between calls"
            providers={providers}
            initial={(p) => String(p.min_interval_ms ?? 0)}
            save={(p, v) => adminApi.setAiProviderThrottle(basePath, p.provider, Number(v || 0))}
            input={{ type: "number", min: 0, max: 10000, step: 100, placeholder: "0 = off" }}
            help="0 = off. 1100 fits a 1 request per second plan."
            onSaved={reload}
          />
        </details>
      </div>
    </>
  );
}
