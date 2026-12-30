import { Plus, X } from "lucide-react";

export function Tag({
  label,
  onRemove,
  color = "var(--bg-secondary)",
  textColor = "var(--text)",
}: {
  label: string;
  onRemove: () => void;
  color?: string;
  textColor?: string;
}) {
  return (
    <span
      style={{
        display: "inline-flex",
        alignItems: "center",
        gap: "var(--space-1)",
        background: color,
        color: textColor,
        padding: "3px 8px 3px 10px",
        maxWidth: "100%",
        overflowWrap: "anywhere",
        borderRadius: "var(--radius-pill)",
        fontSize: "var(--text-xs)",
        fontWeight: 500,
        border: "1px solid var(--border)",
      }}
    >
      {label}
      <button
        type="button"
        onClick={onRemove}
        style={{
          background: "none",
          border: "none",
          cursor: "pointer",
          color: "var(--text-muted)",
          display: "flex",
          padding: 0,
        }}
      >
        <X size={11} />
      </button>
    </span>
  );
}

export function TagInput({
  value,
  onChange,
  onAdd,
  placeholder,
  onPasteList,
}: {
  value: string;
  onChange: (v: string) => void;
  onAdd: () => void;
  /** Given text with commas or new lines when it is pasted: a text box would join the lines. */
  onPasteList?: (text: string) => void;
  placeholder: string;
}) {
  return (
    <div className="settings-tag-input">
      <input
        className="input"
        placeholder={placeholder}
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onPaste={(e) => {
          const pasted = e.clipboardData.getData("text");
          if (!onPasteList || !/[,\n\r]/.test(pasted)) return;
          e.preventDefault();
          onPasteList(value + pasted);
        }}
        onKeyDown={(e) => {
          if (e.key !== "Enter") return;
          e.preventDefault(); // inside a row's form, Enter would also save the row
          onAdd();
        }}
      />
      <button type="button" onClick={onAdd} className="btn btn-secondary" style={{ flexShrink: 0 }}>
        <Plus size={13} />
      </button>
    </div>
  );
}

export function ShowcaseRow({
  name,
  meta,
  order,
  onToggle,
}: {
  name: string;
  meta: string;
  order: number;
  onToggle: () => void;
}) {
  const on = order >= 0;
  return (
    <button
      type="button"
      className={`settings-pick-row${on ? " is-on" : ""}`}
      onClick={onToggle}
      aria-pressed={on}
    >
      <span className="settings-pick-num" aria-hidden>
        {on ? order + 1 : ""}
      </span>
      <span>
        <span className="settings-pick-name">{name}</span>
        {meta ? <span className="settings-pick-meta">{meta}</span> : null}
      </span>
    </button>
  );
}

export function ModelPill({
  active,
  label,
  hint,
  onClick,
}: {
  active: boolean;
  label: string;
  hint: string;
  onClick: () => void;
}) {
  return (
    <button
      type="button"
      className="model-pill"
      onClick={onClick}
      disabled={active}
      style={{
        padding: "10px 14px",
        borderRadius: "var(--radius-sm)",
        cursor: active ? "default" : "pointer",
        border: active ? "1.5px solid var(--accent)" : "1px solid var(--border)",
        background: active ? "var(--accent-light)" : "var(--bg-secondary)",
        textAlign: "left",
        transition: "all 0.15s",
      }}
    >
      <div
        style={{
          fontSize: "var(--text-sm)",
          fontWeight: 600,
          color: active ? "var(--accent)" : "var(--text)",
        }}
      >
        {label}
      </div>
      <div style={{ fontSize: "var(--text-xs)", color: "var(--text-muted)", marginTop: 2 }}>
        {hint}
      </div>
    </button>
  );
}
