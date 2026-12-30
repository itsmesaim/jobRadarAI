import type { AiModelCatalogEntry, ModelPurpose } from "../types";

export const USES: { id: ModelPurpose; label: string }[] = [
  { id: "rating", label: "Rating" },
  { id: "job_chat", label: "Job chat" },
  { id: "apply_pack", label: "Apply pack / CV" },
  { id: "cv_parsing", label: "CV parsing" },
];

export type UseState = "none" | "on" | "default" | "backup" | "off";

export interface ModelRow {
  key: string;
  provider: string;
  model: string;
  label: string;
  price?: AiModelCatalogEntry["price"];
  uses: Partial<Record<ModelPurpose, AiModelCatalogEntry>>;
}

/** The server keeps one entry per (model, use). The admin sees one row per model. */
export function groupModels(entries: AiModelCatalogEntry[]): ModelRow[] {
  const rows = new Map<string, ModelRow>();
  for (const e of entries) {
    const key = `${e.provider}|${e.model}`;
    const row = rows.get(key) ?? {
      key,
      provider: e.provider,
      model: e.model,
      label: e.label || e.model,
      price: e.price,
      uses: {},
    };
    row.uses[e.purpose] = e;
    rows.set(key, row);
  }
  return [...rows.values()].sort((a, b) => a.label.localeCompare(b.label));
}

export function stateOf(e: AiModelCatalogEntry | undefined): UseState {
  if (!e) return "none";
  if (!e.active) return "off";
  if (e.is_default) return "default";
  return e.is_backup ? "backup" : "on";
}

/** The PATCH that moves an existing entry into a state. */
export function patchFor(state: Exclude<UseState, "none">) {
  if (state === "off") return { active: false };
  if (state === "default") return { active: true, is_default: true };
  if (state === "backup") return { active: true, is_backup: true };
  return { active: true, is_default: false, is_backup: false };
}

export const PROVIDERS = ["openai", "anthropic", "mistral", "deepseek", "xai", "ollama"];

/** Users ask for a model by name only. Empty when the name says nothing. */
export function guessProvider(model: string): string {
  const m = model.trim().toLowerCase();
  if (/^(claude|opus|sonnet|haiku)/.test(m)) return "anthropic";
  if (/^(gpt|o\d|chatgpt)/.test(m)) return "openai";
  if (/^(mistral|ministral|magistral|codestral)/.test(m)) return "mistral";
  if (m.startsWith("deepseek")) return "deepseek";
  if (m.startsWith("grok")) return "xai";
  return "";
}
