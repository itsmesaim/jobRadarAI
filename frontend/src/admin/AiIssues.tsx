import { useEffect, useMemo, useState } from "react";
import { toast } from "react-hot-toast";
import { adminApi } from "../api";
import { jobName, providerName, when } from "./names";

export interface Problem {
  key: string;
  job: string;
  provider: string;
  model: string;
  cause: string;
  count: number;
  people: Set<string>;
  last: string;
}
/** Same cause, whatever the id or number in the message is. */
const causeOf = (detail: string) => detail.replace(/[0-9a-f]{8,}|\d+/gi, "#");
const keyOf = (e: any) => [jobName(e.operation), e.model || "", causeOf(e.detail || "")].join("|");

/** One line per problem, not per event: the one that happens most comes first. */
export function groupProblems(events: any[]): Problem[] {
  const groups = new Map<string, Problem>();
  for (const e of events) {
    if (e.kind !== "ai_failure") continue;
    const key = keyOf(e);
    const g = groups.get(key) ?? {
      key,
      job: jobName(e.operation),
      provider: e.provider || "",
      model: e.model || "",
      cause: e.detail || "No details",
      count: 0,
      people: new Set<string>(),
      last: e.at, // events come newest first
    };
    g.count += 1;
    g.provider ||= e.provider || "";
    if (e.email) g.people.add(e.email);
    groups.set(key, g);
  }
  return [...groups.values()].sort((a, b) => b.count - a.count);
}

const uniq = (values: string[]) => [...new Set(values.filter(Boolean))].sort();
const PAGE = 50;

export function AiIssuesPage({ basePath }: { basePath: string }) {
  const [days, setDays] = useState(14);
  const [events, setEvents] = useState<any[] | null>(null);
  const [kind, setKind] = useState("ai_failure");
  const [job, setJob] = useState("");
  const [model, setModel] = useState("");
  const [term, setTerm] = useState("");
  const [open, setOpen] = useState("");
  const [shown, setShown] = useState(PAGE);

  useEffect(() => {
    let stale = false;
    adminApi
      .aiEvents(basePath, { days })
      .then((r) => !stale && setEvents(r.events))
      .catch(() => toast.error("Could not load the AI issues"));
    return () => {
      stale = true;
    };
  }, [basePath, days]);
  useEffect(() => setShown(PAGE), [days, kind, job, model, term, open]);

  const q = term.trim().toLowerCase();
  const matches = useMemo(
    () =>
      (events || []).filter(
        (e) =>
          (!job || jobName(e.operation) === job) &&
          (!model || e.model === model) &&
          `${e.email || ""} ${e.detail || ""}`.toLowerCase().includes(q),
      ),
    [events, job, model, q],
  );
  const problems = useMemo(() => groupProblems(matches), [matches]);
  if (!events) return <p className="ad-empty">Loading...</p>;
  const failures = kind === "ai_failure";
  const list = matches.filter((e) => e.kind === kind && (!failures || !open || keyOf(e) === open));

  return (
    <div className="ad-stack">
      <div className="ad-filters">
        <div className="ops-seg" role="group" aria-label="Kind">
          {[
            ["ai_failure", "Failures"],
            ["chat_escalated", "Stronger model used"],
          ].map(([id, label]) => (
            <button
              key={id}
              type="button"
              className={kind === id ? "is-on" : ""}
              aria-pressed={kind === id}
              onClick={() => setKind(id)}
            >
              {label} <small>{matches.filter((e) => e.kind === id).length}</small>
            </button>
          ))}
        </div>
        <input
          type="search"
          className="input"
          aria-label="Search AI issues"
          placeholder="Search an email or an error"
          value={term}
          onChange={(e) => setTerm(e.target.value)}
        />
        <select
          className="input ad-pick"
          aria-label="Job"
          value={job}
          onChange={(e) => setJob(e.target.value)}
        >
          <option value="">Every job</option>
          {uniq(events.map((e) => jobName(e.operation))).map((o) => (
            <option key={o}>{o}</option>
          ))}
        </select>
        <select
          className="input ad-pick"
          aria-label="Model"
          value={model}
          onChange={(e) => setModel(e.target.value)}
        >
          <option value="">Every model</option>
          {uniq(events.map((e) => e.model)).map((m) => (
            <option key={m}>{m}</option>
          ))}
        </select>
        <select
          className="input ad-pick"
          aria-label="Period"
          value={days}
          onChange={(e) => setDays(Number(e.target.value))}
        >
          <option value={1}>Last 24 hours</option>
          <option value={7}>Last 7 days</option>
          <option value={14}>Last 14 days</option>
          <option value={30}>Last 30 days</option>
        </select>
      </div>

      {failures && (
        <section className="ad-panel">
          <header className="ad-panel-h">
            <h2>What is going wrong</h2>
            {open && (
              <button className="ad-link" onClick={() => setOpen("")}>
                Show every event
              </button>
            )}
          </header>
          {problems.length === 0 ? (
            <p className="ad-empty">No AI failures match. Users got their answers.</p>
          ) : (
            <div className="ad-scroll">
              <table className="ad-table">
                <thead>
                  <tr>
                    <th>Problem</th>
                    <th>Job</th>
                    <th>Model</th>
                    <th className="is-num">Times</th>
                    <th className="is-num">People</th>
                    <th className="is-num">Last seen</th>
                    <th aria-label="Fix" />
                  </tr>
                </thead>
                <tbody>
                  {problems.map((p) => (
                    <tr key={p.key} className={open === p.key ? "is-picked" : ""}>
                      <td>
                        <button
                          type="button"
                          className="usr-name"
                          aria-pressed={open === p.key}
                          onClick={() => setOpen(open === p.key ? "" : p.key)}
                        >
                          {p.cause}
                        </button>
                      </td>
                      <td>{p.job}</td>
                      <td>
                        {p.model || <span className="ad-muted">Not recorded</span>}
                        {p.provider && (
                          <span className="ad-muted"> {providerName(p.provider)}</span>
                        )}
                      </td>
                      <td className="is-num">{p.count}</td>
                      <td className="is-num">{p.people.size}</td>
                      <td className="is-num">{when(p.last)}</td>
                      <td className="is-num">
                        <a className="ad-btn ad-btn-sm" href="#models">
                          Change model
                        </a>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>
      )}

      <section className="ad-panel">
        <header className="ad-panel-h">
          <h2>{failures ? "Each failure" : "Chats sent to a stronger model"}</h2>
          <span>{list.length}</span>
        </header>
        {list.length === 0 ? (
          <p className="ad-empty">Nothing in this period.</p>
        ) : (
          <div className="ad-scroll">
            <table className="ad-table log-table">
              <thead>
                <tr>
                  <th>When</th>
                  <th>User</th>
                  <th>Job</th>
                  <th>Model</th>
                  <th>{failures ? "Error" : "Why"}</th>
                </tr>
              </thead>
              <tbody>
                {list.slice(0, shown).map((e) => (
                  <tr key={e.id}>
                    <td className="ad-muted">{when(e.at)}</td>
                    <td>{e.email || <span className="ad-muted">Unknown</span>}</td>
                    <td>{jobName(e.operation)}</td>
                    <td>{failures ? e.model : `${e.from_model} to ${e.to_model}`}</td>
                    <td>{failures ? e.detail : (e.reasons || []).join(", ")}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {list.length > shown && (
          <div className="ad-pager">
            <button className="ad-btn" onClick={() => setShown(shown + PAGE)}>
              Show {Math.min(PAGE, list.length - shown)} more
            </button>
          </div>
        )}
      </section>
    </div>
  );
}
