import { useEffect, useMemo, useState } from "react";
import { toast } from "react-hot-toast";
import { Download } from "lucide-react";
import { adminApi } from "../api";
import { PROBLEM, SOURCE, errText, when } from "./names";

const EXPORTS: [string, string][] = [
  ["audit", "Admin actions"],
  ["mail", "Email sent"],
  ["ai_events", "AI problems and routing"],
  ["ai_spend", "AI usage and cost per day"],
  ["inbox", "User messages"],
  ["users", "Users overview"],
];
const KINDS = [
  ["admin", "Admin actions"],
  ["mail", "Emails"],
  ["search", "Failed searches"],
  ["source", "Source alerts"],
] as const;
type Kind = (typeof KINDS)[number][0];
export interface LogRow {
  at: string;
  kind: Kind;
  who: string;
  what: string;
}
const PAGE = 50;
const problem = (e: any) => `${SOURCE[e.source] || e.source} ${PROBLEM[e.kind] || e.kind}`;

/** Four separate server lists as one, newest first. */
export function logRows(log: any): LogRow[] {
  return [
    ...(log.audit || []).map((a: any) => ({
      at: a.at,
      kind: "admin" as const,
      who: a.admin || "",
      what: `${String(a.action || "").replace(/_/g, " ")}: ${a.detail}`,
    })),
    ...(log.mail || []).map((m: any) => ({
      at: m.at,
      kind: "mail" as const,
      who: m.admin || "",
      what: `${m.subject}, to ${m.recipients} ${m.recipients === 1 ? "person" : "people"}`,
    })),
    ...(log.failed_crawls || []).map((f: any) => ({
      at: f.at,
      kind: "search" as const,
      who: f.email || "",
      what: f.errors.map(problem).join(", "),
    })),
    ...(log.source_alerts || []).map((a: any) => ({
      at: a.day,
      kind: "source" as const,
      who: "",
      what: problem(a),
    })),
  ].sort((a, b) => String(b.at || "").localeCompare(String(a.at || "")));
}

export function LogsPage({ basePath }: { basePath: string }) {
  const [days, setDays] = useState(30);
  const [log, setLog] = useState<any>(null);
  const [kind, setKind] = useState<Kind | "">("");
  const [term, setTerm] = useState("");
  const [shown, setShown] = useState(PAGE);
  const [file, setFile] = useState(EXPORTS[0][0]);

  useEffect(() => {
    let stale = false;
    adminApi
      .systemLog(basePath, days)
      .then((r) => !stale && setLog(r))
      .catch(() => toast.error("Could not load the logs"));
    return () => {
      stale = true;
    };
  }, [basePath, days]);
  useEffect(() => setShown(PAGE), [days, kind, term]);

  const all = useMemo(() => (log ? logRows(log) : []), [log]);
  const q = term.trim().toLowerCase();
  const found = all.filter((r) => `${r.who} ${r.what}`.toLowerCase().includes(q));
  const rows = found.filter((r) => !kind || r.kind === kind);
  const get = async (format: "csv" | "json") => {
    try {
      await adminApi.downloadExport(basePath, file, format);
    } catch (e) {
      toast.error(errText(e));
    }
  };

  return (
    <div className="ad-stack">
      <section className="ad-panel">
        <div className="ad-filters">
          <input
            type="search"
            className="input"
            aria-label="Search the logs"
            placeholder="Search a person, a word or an action"
            value={term}
            onChange={(e) => setTerm(e.target.value)}
          />
          <div className="ops-seg" role="group" aria-label="Kind">
            {([["", "All"], ...KINDS] as [Kind | "", string][]).map(([id, label]) => (
              <button
                key={id}
                type="button"
                className={kind === id ? "is-on" : ""}
                aria-pressed={kind === id}
                onClick={() => setKind(id)}
              >
                {label} <small>{found.filter((r) => !id || r.kind === id).length}</small>
              </button>
            ))}
          </div>
          <select
            className="input ad-pick"
            aria-label="Period"
            value={days}
            onChange={(e) => setDays(Number(e.target.value))}
          >
            <option value={1}>Last 24 hours</option>
            <option value={7}>Last 7 days</option>
            <option value={30}>Last 30 days</option>
            <option value={90}>Last 90 days</option>
            <option value={365}>Last year</option>
          </select>
        </div>
        {!log ? (
          <p className="ad-empty">Loading...</p>
        ) : rows.length === 0 ? (
          <p className="ad-empty">Nothing matches. Try a longer period or another word.</p>
        ) : (
          <div className="ad-scroll">
            <table className="ad-table log-table">
              <thead>
                <tr>
                  <th>When</th>
                  <th>Kind</th>
                  <th>What</th>
                  <th>Who</th>
                </tr>
              </thead>
              <tbody>
                {rows.slice(0, shown).map((r, i) => (
                  <tr key={i}>
                    <td className="ad-muted">{r.kind === "source" ? r.at : when(r.at)}</td>
                    <td className={r.kind === "search" || r.kind === "source" ? "is-warn" : ""}>
                      {KINDS.find(([id]) => id === r.kind)![1]}
                    </td>
                    <td>{r.what}</td>
                    <td className="ad-muted">{r.who}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {rows.length > shown && (
          <div className="ad-pager">
            <button className="ad-btn" onClick={() => setShown(shown + PAGE)}>
              Show {Math.min(PAGE, rows.length - shown)} more
            </button>
          </div>
        )}
      </section>
      <section className="ad-panel log-files">
        <strong>Download</strong>
        <select
          className="input ad-pick"
          aria-label="Data to download"
          value={file}
          onChange={(e) => setFile(e.target.value)}
        >
          {EXPORTS.map(([id, label]) => (
            <option key={id} value={id}>
              {label}
            </option>
          ))}
        </select>
        <button className="ad-btn" onClick={() => get("csv")}>
          <Download size={14} aria-hidden="true" /> CSV for Excel or Sheets
        </button>
        <button className="ad-btn" onClick={() => get("json")}>
          JSON
        </button>
      </section>
    </div>
  );
}
