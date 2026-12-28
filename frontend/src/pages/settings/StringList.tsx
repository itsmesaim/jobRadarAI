import { useRef, useState } from "react";
import { usePending } from "./pending";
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
  const [checking, setChecking] = useState(0);
  const [refused, setRefused] = useState("");
  // The list as of now: a check can finish after entries were removed or added.
  const latest = useRef(value);
  latest.current = value;
  const running = useRef(new Set<Promise<boolean>>());
  const change = (next: string[]) => {
    latest.current = next;
    onChange(next);
  };

  const refuse = (entry: string, why: string) => {
    setProblem(why);
    setRefused(entry); // already answered: on its own it does not turn Save on
    setText((typed) => typed || entry); // give it back to be corrected
    return false;
  };
  const checkAndAdd = async (v: string) => {
    let bad: string | null = null;
    try {
      bad = check ? await check(v) : null;
    } catch {
      bad = "Could not check that. Try again.";
    }
    if (bad) return refuse(v, bad);
    if (latest.current.includes(v)) return true;
    if (max && latest.current.length >= max) return refuse(v, `Up to ${max} entries.`);
    change([...latest.current, v]);
    return true;
  };
  /** Adds what is typed. False: it was refused. */
  const add = (): Promise<boolean> => {
    const v = text.trim();
    if (!v) return Promise.resolve(true);
    setText("");
    setProblem(null);
    setChecking((n) => n + 1);
    const job = checkAndAdd(v).finally(() => {
      running.current.delete(job);
      setChecking((n) => n - 1);
    });
    running.current.add(job);
    return job;
  };
  const typed = text.trim();
  usePending((typed !== "" && typed !== refused) || checking > 0, async () => {
    const results = await Promise.all([...running.current, add()]);
    return results.every(Boolean);
  });
  return (
    <div role="group" aria-label={label}>
      <div className="s2-chips">
        {value.map((v) => (
          <Tag
            key={v}
            label={v}
            onRemove={() => change(latest.current.filter((x) => x !== v))}
            {...tone}
          />
        ))}
      </div>
      <TagInput
        value={text}
        onChange={setText}
        onAdd={() => void add()}
        placeholder={placeholder}
      />
      {checking > 0 && <p className="s2-note">Checking...</p>}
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
