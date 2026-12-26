import { useState } from "react";
import { Tag, TagInput } from "./widgets";

/** A list of short strings: chips with a remove button, and a box to add one.
 *  `check` may refuse an entry (and say why); `max` caps the list. */
export function StringList({
  value,
  onChange,
  placeholder,
  label,
  max,
  check,
  tone,
}: {
  value: string[];
  onChange: (next: string[]) => void;
  placeholder: string;
  label: string;
  max?: number;
  check?: (entry: string) => Promise<string | null>;
  tone?: { color: string; textColor: string };
}) {
  const [text, setText] = useState("");
  const [problem, setProblem] = useState<string | null>(null);
  const add = async () => {
    const v = text.trim();
    if (!v || (max && value.length >= max)) return;
    if (value.includes(v)) return setText("");
    const bad = check ? await check(v) : null;
    if (bad) return setProblem(bad);
    setProblem(null);
    onChange([...value, v]);
    setText("");
  };
  return (
    <div role="group" aria-label={label}>
      <div className="s2-chips">
        {value.map((v) => (
          <Tag
            key={v}
            label={v}
            onRemove={() => onChange(value.filter((x) => x !== v))}
            {...tone}
          />
        ))}
      </div>
      <TagInput value={text} onChange={setText} onAdd={add} placeholder={placeholder} />
      {problem && (
        <p role="alert" className="s2-error">
          {problem}
        </p>
      )}
    </div>
  );
}

export const listSummary = (items: string[], empty = "None") =>
  items.length ? items.join(", ") : empty;
