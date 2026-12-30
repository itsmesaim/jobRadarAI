import { useRef, useState } from "react";
import { CharCount } from "../../components/CharCount";
import { splitList, tooLong } from "../../utils/limits";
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
  entryMax,
  split,
}: {
  value: string[];
  onChange: (next: string[]) => void;
  placeholder: string;
  label: string;
  max?: number;
  check?: (entry: string) => Promise<string | null>;
  tone?: { color: string; textColor: string };
  /** Longest entry that may be added. Entries already there are left alone. */
  entryMax?: number;
  /** Commas and new lines in what is typed or pasted separate entries. */
  split?: boolean;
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
    // Given back to be corrected, all of them: nothing refused is lost.
    const back = (typed: string) => (split && typed ? `${typed}, ${entry}` : typed || entry);
    setRefused(back); // already answered: on its own it does not turn Save on
    setText(back);
    return false;
  };
  const checkAndAdd = async (v: string) => {
    if (latest.current.includes(v)) return true;
    let bad: string | null = entryMax ? tooLong(`"${v.slice(0, 30)}..."`, v, entryMax) : null;
    try {
      bad ??= check ? await check(v) : null;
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
  const add = (from = text): Promise<boolean> => {
    const v = from.trim();
    if (!v) return Promise.resolve(true);
    setText("");
    setRefused("");
    setProblem(null);
    setChecking((n) => n + 1);
    const all = async () => {
      let ok = true;
      for (const part of splitList(v)) ok = (await checkAndAdd(part)) && ok;
      return ok;
    };
    // One entry goes straight through: an extra step here shows the refusal before
    // "Checking..." is gone.
    const job = (split ? all() : checkAndAdd(v)).finally(() => {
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
        onPasteList={split ? (pasted) => void add(pasted) : undefined}
        placeholder={placeholder}
      />
      {entryMax && <CharCount value={typed} max={entryMax} />}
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
