import { useMemo, useState } from "react";
import { TIMEZONE_OPTIONS } from "./constants";

/** "14:05" now in that zone, or "" for a name the browser does not know. */
export function localTime(zone: string, now: Date = new Date()): string {
  try {
    return new Intl.DateTimeFormat([], {
      hour: "2-digit",
      minute: "2-digit",
      timeZone: zone,
    }).format(now);
  } catch {
    return "";
  }
}

/** Browsers disagree on some city names (Kolkata or Calcutta), so a search tries both. */
const PAIRS: [string, string][] = [
  ["kolkata", "calcutta"],
  ["kyiv", "kiev"],
  ["yangon", "rangoon"],
  ["ho_chi_minh", "saigon"],
  ["kathmandu", "katmandu"],
];
const same = (q: string) => PAIRS.flatMap(([a, b]) => (q === a ? [b] : q === b ? [a] : []));

/** The zones matching what was typed ("dub" finds Europe/Dublin), best matches first. */
export function filterZones(query: string, zones: string[] = TIMEZONE_OPTIONS, limit = 50) {
  const typed = query
    .trim()
    .toLowerCase()
    .replace(/[\s_]+/g, "_");
  if (!typed) return zones.slice(0, limit);
  const qs = [typed, ...same(typed)];
  const starts: string[] = [];
  const contains: string[] = [];
  for (const z of zones) {
    const name = z.toLowerCase();
    const city = name.split("/").pop() ?? name;
    if (qs.some((q) => city.startsWith(q) || name.startsWith(q))) starts.push(z);
    else if (qs.some((q) => name.includes(q))) contains.push(z);
  }
  return [...starts, ...contains].slice(0, limit);
}

/** Type to search, pick from the list. Shows the current time in each zone. */
export function TimezonePicker({
  value,
  onChange,
  zones = TIMEZONE_OPTIONS,
}: {
  value: string;
  onChange: (zone: string) => void;
  zones?: string[];
}) {
  const [query, setQuery] = useState("");
  const [open, setOpen] = useState(false);
  const matches = useMemo(() => filterZones(query, zones), [query, zones]);
  const nice = (z: string) => z.replace(/_/g, " ");
  return (
    <div className="s2-tz">
      <input
        className="input"
        role="combobox"
        aria-label="Timezone"
        aria-expanded={open}
        aria-controls="s2-tz-list"
        autoComplete="off"
        placeholder="Search a city or region"
        value={open ? query : nice(value)}
        onFocus={() => {
          setQuery("");
          setOpen(true);
        }}
        onChange={(e) => {
          setQuery(e.target.value);
          setOpen(true);
        }}
        onKeyDown={(e) => {
          if (e.key === "Escape") setOpen(false);
          if (e.key === "Enter" && open && matches[0]) {
            e.preventDefault();
            onChange(matches[0]);
            setOpen(false);
          }
        }}
        onBlur={() => setTimeout(() => setOpen(false), 120)}
      />
      {open && (
        <ul id="s2-tz-list" role="listbox" className="s2-tz-list">
          {matches.length === 0 && <li className="s2-tz-none">No timezone matches</li>}
          {matches.map((z) => (
            <li
              key={z}
              role="option"
              aria-selected={z === value}
              onMouseDown={(e) => {
                e.preventDefault();
                onChange(z);
                setOpen(false);
              }}
            >
              <span>{nice(z)}</span>
              <small>{localTime(z)}</small>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
