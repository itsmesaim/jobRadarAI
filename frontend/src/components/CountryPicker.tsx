import { useState } from "react";
import { COUNTRIES, MAX_MARKETS, REGIONS } from "../utils/markets";

/** Pick a country: type to search, or narrow by Europe, GCC or Americas. */
export function CountryPicker({
  taken,
  value,
  onChange,
  onAddMany,
}: {
  taken: string[];
  value: string;
  onChange: (country: string) => void;
  /** Adds every free country of the chosen region. */
  onAddMany: (countries: string[]) => void;
}) {
  const [query, setQuery] = useState("");
  const [region, setRegion] = useState("");
  const q = query.trim().toLowerCase();
  const free = COUNTRIES.filter((c) => !taken.includes(c));
  const shown = free.filter(
    (c) => (!region || REGIONS[region].includes(c)) && (!q || c.toLowerCase().includes(q)),
  );
  const regionFree = region ? free.filter((c) => REGIONS[region].includes(c)) : [];
  const room = MAX_MARKETS - taken.length;
  const filtering = !!q || !!region;
  return (
    <div className="s2-stack" style={{ maxWidth: "none" }}>
      <input
        className="input"
        aria-label="Search countries"
        placeholder="Search, e.g. Saudi"
        value={query}
        onChange={(e) => setQuery(e.target.value)}
        style={{ maxWidth: 260 }}
      />
      <div className="s2-pills" role="group" aria-label="Region">
        {Object.keys(REGIONS).map((r) => (
          <button
            key={r}
            type="button"
            aria-pressed={region === r}
            className={region === r ? "on" : ""}
            onClick={() => setRegion(region === r ? "" : r)}
          >
            {r}
          </button>
        ))}
      </div>
      <select
        className="input"
        aria-label="Country to add"
        disabled={room <= 0}
        value={value}
        size={filtering ? Math.min(8, shown.length + 1) : undefined}
        onChange={(e) => onChange(e.target.value)}
        style={{ maxWidth: 260 }}
      >
        <option value="">{shown.length || !filtering ? "Choose a country" : "No match"}</option>
        {shown.map((c) => (
          <option key={c}>{c}</option>
        ))}
      </select>
      {region && regionFree.length > 0 && regionFree.length <= room && (
        <button
          type="button"
          className="btn btn-secondary btn-sm"
          onClick={() => onAddMany(regionFree)}
        >
          Add all {regionFree.length} {region} countries
        </button>
      )}
      {region && regionFree.length > room && (
        <span className="s2-note">
          {region} has {regionFree.length} countries to add and you have room for {room}. Pick the
          ones you want.
        </span>
      )}
    </div>
  );
}
