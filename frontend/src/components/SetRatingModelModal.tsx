import { useState } from "react";
import { Cpu } from "lucide-react";
import { Modal, ModalActions, ModalNote } from "./Modal";
import { providerName } from "../admin/names";
import { PROVIDERS, guessProvider } from "../utils/modelRows";
import type { AiModelCatalogEntry } from "../types";

/** Gives one user a model for one job. It may be a model nobody else has. */
export function SetRatingModelModal({
  title,
  userEmail,
  current,
  request,
  models,
  busy,
  onSubmit,
  onCancel,
}: {
  title: string;
  userEmail: string;
  current?: { provider: string; model: string };
  request?: { model: string; note: string } | null;
  models: AiModelCatalogEntry[];
  busy: boolean;
  onSubmit: (provider: string, model: string) => void;
  onCancel: () => void;
}) {
  const providerOf = (model: string) =>
    models.find((m) => m.model === model.trim())?.provider || guessProvider(model);
  const first = request?.model || current?.model || "";
  const [model, setModel] = useState(first);
  const [provider, setProvider] = useState(
    providerOf(first) || (first === current?.model ? current.provider : ""),
  );
  const known = models.some((m) => m.provider === provider && m.model === model.trim());

  return (
    <Modal
      titleId="set-rating-model-modal-title"
      icon={Cpu}
      title={title}
      subtitle={`Only for ${userEmail}`}
      zIndex={1100}
      onCancel={onCancel}
    >
      {request && (
        <ModalNote>
          Asked for <strong>{request.model}</strong>
          {request.note ? `: "${request.note}"` : ""}
        </ModalNote>
      )}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          onSubmit(provider, model.trim());
        }}
      >
        <label className="ops-field">
          <span>Model id</span>
          <input
            className="input"
            list="give-model-ids"
            value={model}
            required
            autoFocus
            placeholder="Pick one or type its exact id"
            onChange={(e) => {
              setModel(e.target.value);
              const found = providerOf(e.target.value);
              if (found) setProvider(found);
            }}
          />
          <datalist id="give-model-ids">
            {models.map((m) => (
              <option key={m.id} value={m.model}>
                {m.label}
              </option>
            ))}
          </datalist>
        </label>
        <label className="ops-field">
          <span>Provider</span>
          <select
            className="input"
            value={provider}
            required
            onChange={(e) => setProvider(e.target.value)}
          >
            <option value="">Pick one</option>
            {PROVIDERS.map((p) => (
              <option key={p} value={p}>
                {providerName(p)}
              </option>
            ))}
          </select>
        </label>
        {model.trim() && !known && (
          <p className="ad-note" style={{ marginBottom: 16 }}>
            This model is not in your list. Use the provider's exact id: a wrong one makes this
            user's requests fail. Set its price under AI billing, Prices, so the cost is counted.
          </p>
        )}
        <ModalActions>
          <button
            type="submit"
            disabled={busy || !model.trim() || !provider}
            className="btn btn-primary"
          >
            {busy ? "Saving..." : "Give it and email the user"}
          </button>
          <button type="button" onClick={onCancel} disabled={busy} className="btn btn-ghost">
            Cancel
          </button>
        </ModalActions>
      </form>
    </Modal>
  );
}
