import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import toast from "react-hot-toast";
import { Cpu, Search } from "lucide-react";
import { crawlerApi, userApi } from "../../../api/index";
import { askConfirm } from "../../../components/askConfirm";
import { RequestModelModal } from "../../../components/RequestModelModal";
import { CREDITS_REFETCH, fmtCredits } from "../../../utils/credits";
import { PREFERENCES_KEY } from "../../../utils/queryKeys";
import type { AiModelCatalogEntry, ModelPurpose, UserPreferences } from "../../../types";
import { DEFAULT_MODEL_VALUE } from "../constants";
import { EditableRow } from "../EditableRow";
import { UsageTile } from "../UsageTile";
import { ModelPill } from "../widgets";
import { usePrefs } from "../usePrefs";

export const AI_FIELDS = [
  "rating_provider",
  "rating_model",
  "rating_model_request",
  "apply_pack_provider",
  "apply_pack_model",
  "apply_pack_model_request",
  "cv_parsing_provider",
  "cv_parsing_model",
  "cv_parsing_model_request",
  "calibration_notes",
  "calibration_notes_updated_at",
  "calibration_notes_source_count",
] as const satisfies readonly (keyof UserPreferences)[];

type Pick = { provider: string; model: string };

/** The model chosen in a draft, as a "provider::model" value, or the default marker. */
export const pickValue = (p: Pick) =>
  p.provider ? `${p.provider}::${p.model}` : DEFAULT_MODEL_VALUE;

/** Switching to another provider sends your data there, so it needs a yes first. */
export const providerChanged = (before: Pick, after: Pick) => before.provider !== after.provider;

const PURPOSES = [
  {
    purpose: "rating" as ModelPurpose,
    label: "Rating model",
    hint: "Scores crawled jobs. Hundreds of calls. Prefer a cheap or local model",
    p: "rating_provider",
    m: "rating_model",
    r: "rating_model_request",
  },
  {
    purpose: "apply_pack" as ModelPurpose,
    label: "Apply pack and tailored CV model",
    hint: "Writes the tailored CV and cover letter. A few calls",
    p: "apply_pack_provider",
    m: "apply_pack_model",
    r: "apply_pack_model_request",
  },
  {
    purpose: "cv_parsing" as ModelPurpose,
    label: "CV parsing model",
    hint: "Turns your uploaded CV into structured data. Runs on upload",
    p: "cv_parsing_provider",
    m: "cv_parsing_model",
    r: "cv_parsing_model_request",
  },
] as const;

function ModelRow({
  cfg,
  prefs,
  saveRow,
}: {
  cfg: (typeof PURPOSES)[number];
  prefs: UserPreferences;
  saveRow: (patch: Partial<UserPreferences>) => Promise<void>;
}) {
  const queryClient = useQueryClient();
  const [asking, setAsking] = useState(false);
  const { data } = useQuery({
    queryKey: ["ai-models", cfg.purpose],
    queryFn: () => userApi.getAiModels(cfg.purpose),
  });
  const models: AiModelCatalogEntry[] = data?.models || [];
  const providers = Array.from(new Set(models.map((m) => m.provider)));
  const def = models.find((m) => m.is_default);
  const defLabel = def ? `App default (${def.label})` : "App default";
  const current: Pick = { provider: prefs[cfg.p], model: prefs[cfg.m] };
  const requested = prefs[cfg.r];
  const labelOf = (p: Pick) =>
    p.provider
      ? models.find((m) => m.provider === p.provider && m.model === p.model)?.label ||
        `${p.provider}/${p.model}`
      : defLabel;
  const request = useMutation({
    mutationFn: ({ model, note }: { model: string; note: string }) =>
      userApi.requestModel(model, note, cfg.purpose),
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: PREFERENCES_KEY });
      toast.success("Request sent, we'll email you when it's ready");
      setAsking(false);
    },
    onError: (e: { response?: { status?: number; data?: { detail?: string } } }) =>
      toast.error(
        e.response?.status === 429
          ? (e.response.data?.detail ?? "Too many requests")
          : "Failed to send request",
      ),
  });
  return (
    <>
      <EditableRow
        id={`model-${cfg.purpose}`}
        label={cfg.label}
        hint={cfg.hint}
        summary={labelOf(current)}
        source={current}
        onSave={async (d) => {
          if (providerChanged(current, d)) {
            const yes = await askConfirm({
              title: "Switch AI model?",
              body: `Your data will be sent to ${labelOf(d)} from now on. This replaces your current selection.`,
              yes: `Switch to ${labelOf(d)}`,
            });
            if (!yes) throw new Error("Not switched.");
          }
          await saveRow({ [cfg.p]: d.provider, [cfg.m]: d.model });
        }}
      >
        {({ draft, update }) => (
          <div className="s2-stack" style={{ maxWidth: "none" }}>
            <div className="settings-exp-levels">
              <ModelPill
                active={!draft.provider}
                label={defLabel}
                hint="App's recommended choice"
                onClick={() => update({ provider: "", model: "" })}
              />
            </div>
            {providers.map((prov) => (
              <div key={prov}>
                <div className="settings-eyebrow">{prov}</div>
                <div className="settings-exp-levels">
                  {models
                    .filter((m) => m.provider === prov)
                    .map((m) => (
                      <ModelPill
                        key={m.id}
                        active={draft.provider === m.provider && draft.model === m.model}
                        label={m.label}
                        hint={[
                          m.est_credits != null
                            ? `about ${m.est_credits} credits per ${cfg.purpose === "apply_pack" ? "CV pack" : "rating"}`
                            : "",
                          m.data_note || "",
                        ]
                          .filter(Boolean)
                          .join(". ")}
                        onClick={() => update({ provider: m.provider, model: m.model })}
                      />
                    ))}
                </div>
              </div>
            ))}
            <div>
              <button
                type="button"
                className="btn btn-ghost btn-sm"
                disabled={!!requested}
                onClick={() => setAsking(true)}
              >
                {requested ? "Request pending" : "Request a different model"}
              </button>
              {requested && (
                <span className="s2-note">
                  {" "}
                  "{requested.model}": we'll email you when it's ready
                </span>
              )}
            </div>
          </div>
        )}
      </EditableRow>
      {asking && (
        <RequestModelModal
          busy={request.isPending}
          onSubmit={(model, note) => request.mutate({ model, note })}
          onCancel={() => setAsking(false)}
        />
      )}
    </>
  );
}

function Allowance() {
  const { data: usage } = useQuery({
    queryKey: ["crawl-status"],
    queryFn: crawlerApi.status,
    refetchInterval: 60000,
    ...CREDITS_REFETCH,
  });
  const isFull = !!(
    usage?.is_admin ||
    usage?.token_quota_unlimited ||
    usage?.full_access ||
    (usage?.full_access_until && new Date(usage.full_access_until) > new Date())
  );
  const daily = usage?.daily_token_limit ?? 0;
  const monthly = usage?.monthly_token_limit ?? 0;
  const topup =
    (usage as { topup_credits_remaining?: number } | undefined)?.topup_credits_remaining ?? 0;
  const left = (limit: number, used: number) =>
    isFull || limit <= 0 ? "" : `${fmtCredits(Math.max(0, limit - used))} left`;
  return (
    <div className="s2-row" data-tour="credits">
      <div className="s2-k">
        Your allowance<small>Daily credits reset at midnight, monthly ones on the 1st</small>
      </div>
      <div className="s2-v s2-wide">
        <div className="settings-usage-grid">
          <UsageTile
            icon={<Search size={13} />}
            label="Searches today"
            unlimited={isFull}
            used={usage?.searches_used ?? 0}
            limit={usage?.search_limit ?? 0}
            left={
              isFull
                ? ""
                : `${Math.max(0, (usage?.search_limit ?? 0) - (usage?.searches_used ?? 0))} left`
            }
          />
          <UsageTile
            icon={<Cpu size={13} />}
            label="AI credits today"
            unlimited={isFull}
            uncapped={!isFull && daily <= 0}
            used={usage?.daily_tokens_used ?? 0}
            limit={daily}
            left={left(daily, usage?.daily_tokens_used ?? 0)}
          />
          <UsageTile
            icon={<Cpu size={13} />}
            label="AI credits this month"
            unlimited={isFull}
            uncapped={!isFull && monthly <= 0}
            used={usage?.monthly_tokens_used ?? 0}
            limit={monthly}
            left={left(monthly, usage?.monthly_tokens_used ?? 0)}
          />
        </div>
        <p className="s2-note">
          One allowance pays for scoring jobs, chatting about a job, reading your CV and writing
          tailored CVs.
          {topup > 0 &&
            ` You also have ${fmtCredits(topup)} recharged credits, used once the daily ones run out.`}
        </p>
      </div>
    </div>
  );
}

function Calibration({ prefs }: { prefs: UserPreferences }) {
  const queryClient = useQueryClient();
  const refresh = useMutation({
    mutationFn: userApi.regenerateCalibrationNotes,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: PREFERENCES_KEY });
      toast.success("Calibration notes refreshed");
    },
    onError: (e: { response?: { data?: { detail?: string } } }) =>
      toast.error(e.response?.data?.detail || "Failed to refresh, try again"),
  });
  const n = prefs.calibration_notes_source_count;
  return (
    <div className="s2-row">
      <div className="s2-k">
        Rating calibration
        <small>Standing rules learned from your rating feedback, applied to every rating</small>
      </div>
      <div className="s2-v s2-wide">
        {prefs.calibration_notes ? (
          <>
            <pre className="s2-pre">{prefs.calibration_notes}</pre>
            <p className="s2-note">
              {n > 0 && `Based on ${n} feedback entr${n === 1 ? "y" : "ies"}`}
              {prefs.calibration_notes_updated_at &&
                `${n > 0 ? " · " : ""}updated ${new Date(prefs.calibration_notes_updated_at).toLocaleDateString()}`}
            </p>
          </>
        ) : (
          <span className="s2-empty">
            No standing rules yet. Leave stars or a comment on at least 3 ratings.
          </span>
        )}
      </div>
      <button
        type="button"
        className="btn btn-secondary"
        disabled={refresh.isPending}
        onClick={() => refresh.mutate()}
      >
        {refresh.isPending ? "Refreshing..." : "Refresh now"}
      </button>
    </div>
  );
}

export function AiSection() {
  const { prefs, saveRow } = usePrefs();
  const [advanced, setAdvanced] = useState(false);
  if (!prefs) return <p className="s2-loading">Loading...</p>;
  return (
    <div className="s2-card">
      <h2>AI and credits</h2>
      <Allowance />
      <button
        type="button"
        className="s2-adv"
        aria-expanded={advanced}
        onClick={() => setAdvanced((v) => !v)}
      >
        <span>Advanced</span>
        <span>AI models and rating calibration {advanced ? "\u25B4" : "\u25BE"}</span>
      </button>
      {advanced && (
        <>
          {PURPOSES.map((cfg) => (
            <ModelRow key={cfg.purpose} cfg={cfg} prefs={prefs} saveRow={saveRow} />
          ))}
          <Calibration prefs={prefs} />
        </>
      )}
    </div>
  );
}
