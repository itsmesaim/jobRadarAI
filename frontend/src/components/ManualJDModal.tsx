import { useEffect, useRef, useState } from "react";
import { X, Link, FileText, Loader, Check } from "lucide-react";
import toast from "react-hot-toast";
import { jobsApi, scrapeApi } from "../api/index";
import { Overlay } from "./Modal";
import { parseLimitKindFromDetail, type LimitKind } from "./LimitContactModal";

interface Props {
  onClose: () => void;
  onAdded: (id?: string) => void;
  onLimitReached?: (kind: LimitKind) => void;
  canRate?: boolean;
  ratingsRemaining?: number;
}

type RatingResult = {
  score: number;
  verdict: string;
  matched_strengths: string[];
  gaps: string[];
  work_rights_note?: string;
};

type ManualJDResponse = {
  message: string;
  id?: string;
  detail?: string;
  score?: number;
  verdict?: string;
  matched_strengths?: string[];
  gaps?: string[];
  insufficient_info?: boolean;
  work_rights_note?: string;
};

const EMPTY = { title: "", company: "", location: "", url: "", jd_text: "" };
/** Filled in from the posting, with the longest value the server takes. */
const AUTO = { title: 120, company: 100, location: 100 } as const;
const SCORE_WAIT_MS = 3000;
/** What a link gave us. `guess_text` is the text as names are guessed from it: one line, so a
 * bullet is not a label, and without the `unread` blocks. */
type Page = Found & { text: string; guess_text: string; unread: string[] };
/** A line the user may add to the text to say who is hiring, or where. */
const USER_LINE = /^(company|location)\s*:\s*(\S.+)$/i;
const linesOf = (text: string) => text.split("\n").map((line) => line.trim());
const oneLine = (text: string) => text.replace(/\s+/g, " ").trim();
type Found = Partial<Record<keyof typeof AUTO | "salary_text", string>> & {
  visa?: "" | "offered" | "not_offered";
};

export function ManualJDModal({
  onClose,
  onAdded,
  onLimitReached,
  canRate = true,
  ratingsRemaining,
}: Props) {
  const [tab, setTab] = useState<"url" | "paste">("paste");
  const [url, setUrl] = useState("");
  const [scraping, setScraping] = useState(false);
  const [form, setForm] = useState(EMPTY);
  // The form as it is now: an answer that comes in later must not work on an old copy.
  const latest = useRef(form);
  const page = useRef<Page | null>(null); // what a link gave us, while it is in the box
  const pastes = useRef<string[]>([]);
  // Lines of the post, and of a note that stood there before it: not added by the user since.
  const known = useRef<string[]>([]);
  const change = (fields: Partial<typeof EMPTY>) => {
    latest.current = { ...latest.current, ...fields };
    if (!latest.current.jd_text.trim()) {
      page.current = null;
      pastes.current = [];
      known.current = [];
    }
    setForm(latest.current);
  };
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<RatingResult | null>(null);
  const [reading, setReading] = useState(false);
  const hints = useRef<Found>({});
  // Where a field's value came from, when it is not a guess from pasted text: typed in the
  // field, a line the user added, or a fetched link.
  const source = useRef<Partial<Record<keyof typeof AUTO | "pay", "typed" | "line" | "link">>>({});
  const fetchedUrl = useRef("");
  const typeField = (key: keyof typeof AUTO, value: string) => {
    source.current[key] = value ? "typed" : undefined;
    change({ [key]: value });
  };
  const lastRead = useRef("");
  const pending = useRef<Promise<void>>(Promise.resolve());

  /** Put in what the posting says, only where nothing stands yet. A guessed location
   * follows the newest text, but is never emptied. */
  const fill = (found: Found, newest = true, link = false) => {
    const next: Partial<typeof EMPTY> = {};
    for (const key of Object.keys(AUTO) as (keyof typeof AUTO)[])
      if (!latest.current[key]) {
        next[key] = (found[key] || "").slice(0, AUTO[key]);
        source.current[key] = link && next[key] ? "link" : undefined;
      }
    if (newest && found.location && !source.current.location)
      next.location = found.location.slice(0, AUTO.location);
    if (newest) {
      hints.current = { salary_text: found.salary_text, visa: found.visa };
      source.current.pay = link ? "link" : undefined;
    }
    change(next);
  };

  // Once per distinct text. What a linked page's own data said stays right while it is in the box.
  const readPosting = async (text: string, fetched = false) => {
    const said = page.current;
    const t = text.trim();
    if (t === lastRead.current) return;
    lastRead.current = t;
    const link = !!said && !pastes.current.includes(t);
    if (fetched && said) fill(said, true, link);
    if (t.length < 200 || (fetched && said?.title && said.company)) return;
    setReading(true);
    try {
      const found = await jobsApi.parseText(t);
      // Another posting was pasted meanwhile: this answer is about the old one.
      const newest = lastRead.current === t;
      if (newest || asRead().includes(t))
        fill(
          {
            ...found,
            location: said?.location || found.location,
            salary_text: said?.salary_text || found.salary_text,
            visa: said?.visa || found.visa,
          },
          newest,
          link,
        );
    } catch {
      // Extraction is a convenience; the user can still type the fields.
      if (lastRead.current === t) lastRead.current = "";
    }
    setReading(false);
  };
  const read = (...args: Parameters<typeof readPosting>) => {
    pending.current = Promise.all([pending.current, readPosting(...args)]).then(() => {});
  };

  /** The text in the box as the guessing gets it. Lines the user added to a page stay lines. */
  const asRead = () => {
    const text = latest.current.jd_text;
    const { text: shown, guess_text, unread } = page.current ?? {};
    if (!shown) return text;
    if (text.includes(shown)) return text.replace(shown, () => guess_text ?? oneLine(shown));
    const left = (unread ?? []).reduce(
      (t, block) => t.replace(`\n${block}\n`, "\n"),
      `\n${text}\n`,
    );
    return oneLine(left); // the page was edited
  };
  /** Other text now stands in the box: what was guessed from the old one goes. What the user
   * typed stays, and with `keepLink` what a fetched link gave. */
  const startOver = (keepLink: boolean) => {
    const next: Partial<typeof EMPTY> = {};
    for (const key of Object.keys(AUTO) as (keyof typeof AUTO)[])
      if (source.current[key] !== "typed" && !(keepLink && source.current[key] === "link")) {
        next[key] = "";
        source.current[key] = undefined;
      }
    if (!keepLink || source.current.pay !== "link") hints.current = {};
    lastRead.current = "";
    change(next);
  };
  /** A "Company:" or "Location:" line the user added beats a guess, never a typed field. */
  const applyAddedLines = () => {
    for (const line of linesOf(latest.current.jd_text)) {
      const [, label, value] = (!known.current.includes(line) && line.match(USER_LINE)) || [];
      if (!label) continue;
      const key = label.toLowerCase() as "company" | "location";
      if (source.current[key] === "typed") continue;
      source.current[key] = page.current ? "link" : "line"; // added to a page: part of it
      change({ [key]: value.slice(0, AUTO[key]) });
    }
  };
  /** Read the pasted text only. What the user wrote beside it is read when the box is left. */
  const readPaste = (raw: string) => {
    const pasted = raw.replace(/\r\n?/g, "\n").trim();
    if (!pasted) return;
    pastes.current.push(pasted);
    known.current.push(...linesOf(latest.current.jd_text));
    if (pasted.includes("\n")) known.current.push(...linesOf(pasted));
    // once it is in the box
    window.setTimeout(() => {
      const box = latest.current.jd_text.trim();
      // the paste is all there is (its end is cut when it is too long for the box)
      if (box && pasted.startsWith(box)) {
        if (pasted !== lastRead.current) startOver(true);
        page.current = null;
        pastes.current = [pasted];
        known.current = pasted.includes("\n") ? linesOf(pasted) : [];
      }
      applyAddedLines();
      read(pasted);
    }, 0);
  };
  const readBox = () => {
    // a post that was typed or dropped in: its lines are not added to anything
    if (!known.current.length) known.current = linesOf(latest.current.jd_text);
    applyAddedLines();
    read(asRead());
  };

  const handleScrape = async () => {
    if (!url.trim()) {
      toast.error("Enter a URL");
      return;
    }
    setScraping(true);
    try {
      const data = await scrapeApi.fetchJobFromUrl(url);
      startOver(url.trim() === fetchedUrl.current);
      fetchedUrl.current = url.trim();
      change({ url, jd_text: data.text });
      page.current = data; // after the box is filled: an empty box forgets its page
      pastes.current = [];
      known.current = linesOf(data.text);
      read(asRead(), true);
      setTab("paste");
      if (data.truncated)
        toast("That page is long: we kept the first 20,000 characters. Check nothing is missing.", {
          duration: 8000,
        });
      else toast.success("Job details fetched, review and rate");
    } catch (err: any) {
      toast.error(
        err.response?.data?.detail ||
          "Could not open that link. Paste the job description instead.",
      );
      setTab("paste");
    } finally {
      setScraping(false);
    }
  };

  const handleRate = async () => {
    if (!canRate) {
      toast.error(
        "Daily rating limit reached. Job can be saved but not rated until your quota resets.",
        { duration: 6000 },
      );
      onLimitReached?.("rating");
      return;
    }
    setLoading(true);
    if (!latest.current.title || !latest.current.company)
      // the details of a job pasted a moment ago, when they come soon
      await Promise.race([
        pending.current,
        new Promise((done) => window.setTimeout(done, SCORE_WAIT_MS)),
      ]);
    const job = latest.current;
    const problem =
      !job.title || !job.company || !job.jd_text
        ? "Add the job title, company and job description"
        : job.url.trim() && !/^https?:\/\//i.test(job.url.trim())
          ? "Job URL must start with http:// or https://"
          : "";
    if (problem) {
      toast.error(problem);
      setLoading(false);
      return;
    }
    try {
      const res = (await jobsApi.addManual({
        ...job,
        salary_text: hints.current.salary_text || "",
        guess_text: page.current ? asRead() : "",
      })) as ManualJDResponse;

      if (res.message?.toLowerCase().includes("limit reached")) {
        const isToken = res.message.toLowerCase().includes("token");
        const detail =
          res.detail ||
          (isToken
            ? "Daily AI token limit reached. Job saved, try again tomorrow or contact support."
            : "Daily rating limit reached. Job saved, you can rate it later from your list.");
        toast.error(detail, { duration: 6000 });
        onAdded(res.id);
        onClose();
        onLimitReached?.(isToken ? parseLimitKindFromDetail(detail) : "rating");
        return;
      }

      if (res.insufficient_info) {
        toast(res.verdict || "Not enough information to score.", { duration: 6000 });
        onAdded(res.id);
        onClose();
        return;
      }

      if (res.score == null || !res.verdict || !res.matched_strengths || !res.gaps) {
        toast.error(res.detail || "Could not rate this job. Try again later.");
        onAdded(res.id);
        return;
      }

      setResult({
        score: res.score,
        verdict: res.verdict,
        matched_strengths: res.matched_strengths,
        gaps: res.gaps,
        work_rights_note: res.work_rights_note,
      });
      onAdded(res.id);
    } catch (err: any) {
      const detail = err.response?.data?.detail;
      if (detail === "Job already exists.") {
        toast.error("This job is already in your list");
      } else {
        toast.error(detail || "Failed to rate job");
      }
    } finally {
      setLoading(false);
    }
  };

  // A click beside the window or Escape must not throw away what was typed or pasted.
  const closeIfEmpty = () => {
    const typed = url || Object.values(form).some(Boolean);
    if (result || !typed) onClose();
  };
  const { salary_text: salary, visa } = hints.current;

  const tag = (g: string) => g.replace(/^\s*\[(Essential|Preferred)\]\s*/i, "");

  return (
    <Overlay
      dim={0.45}
      blur
      role="dialog"
      aria-modal="true"
      aria-labelledby="mj-title"
      onClick={closeIfEmpty}
      onEscape={closeIfEmpty}
    >
      <div className="mj" onClick={(e) => e.stopPropagation()}>
        <header className="mj-head">
          <div>
            <h2 id="mj-title" className="mj-title">
              {result ? "Your score" : "Add a job"}
            </h2>
            {!result && <p className="mj-sub">Paste a posting and we score it against your CV.</p>}
          </div>
          <button type="button" className="mj-close" onClick={onClose} aria-label="Close">
            <X size={18} />
          </button>
        </header>

        {!result ? (
          <div className="mj-body">
            <div className="mj-tabs" role="tablist">
              {[
                { id: "paste", icon: FileText, label: "Paste the posting" },
                { id: "url", icon: Link, label: "From a link" },
              ].map(({ id, icon: Icon, label }) => (
                <button
                  key={id}
                  type="button"
                  role="tab"
                  aria-selected={tab === id}
                  className={`mj-tab${tab === id ? " is-on" : ""}`}
                  onClick={() => setTab(id as "url" | "paste")}
                >
                  <Icon size={15} />
                  {label}
                </button>
              ))}
            </div>

            {tab === "url" ? (
              <div className="mj-field">
                <label className="label" htmlFor="mj-url">
                  Link to the job
                </label>
                <div className="mj-row">
                  <input
                    id="mj-url"
                    className="input"
                    placeholder="https://irishjobs.ie/job/..."
                    value={url}
                    onChange={(e) => setUrl(e.target.value)}
                    onKeyDown={(e) => e.key === "Enter" && handleScrape()}
                  />
                  <button
                    type="button"
                    onClick={handleScrape}
                    disabled={scraping}
                    className="btn btn-primary"
                  >
                    {scraping ? <Loader size={14} className="animate-spin" /> : "Fetch"}
                  </button>
                </div>
                <p className="mj-hint">We read the description from the page for you.</p>
              </div>
            ) : (
              <>
                <div className="mj-field">
                  <label className="label" htmlFor="mj-text">
                    The whole job page
                  </label>
                  <textarea
                    id="mj-text"
                    className="input mj-text"
                    placeholder="Copy everything from the posting and paste it here. We pick out the role, company, pay and visa details."
                    value={form.jd_text}
                    maxLength={40000}
                    onChange={(e) => change({ jd_text: e.target.value })}
                    onPaste={(e) => readPaste(e.clipboardData.getData("text"))}
                    onBlur={readBox}
                  />
                  <p className="mj-hint">
                    {reading ? "Reading the posting..." : `${form.jd_text.length} characters`}
                  </p>
                </div>

                {(salary || visa) && (
                  <div className="mj-chips">
                    {salary && <span className="mj-chip">{salary}</span>}
                    {visa === "not_offered" && (
                      <span className="mj-chip">Says no visa sponsorship</span>
                    )}
                    {visa === "offered" && (
                      <span className="mj-chip">Mentions visa sponsorship</span>
                    )}
                  </div>
                )}

                <div className="mj-grid">
                  <div className="mj-field">
                    <label className="label" htmlFor="mj-role">
                      Role
                    </label>
                    <input
                      id="mj-role"
                      className="input"
                      placeholder="Filled in from the posting"
                      maxLength={120}
                      value={form.title}
                      onChange={(e) => typeField("title", e.target.value)}
                    />
                  </div>
                  <div className="mj-field">
                    <label className="label" htmlFor="mj-company">
                      Company
                    </label>
                    <input
                      id="mj-company"
                      className="input"
                      placeholder="Filled in from the posting"
                      maxLength={100}
                      value={form.company}
                      onChange={(e) => typeField("company", e.target.value)}
                    />
                  </div>
                </div>

                <div className="mj-field">
                  <label className="label" htmlFor="mj-location">
                    Location <span className="mj-opt">(optional)</span>
                  </label>
                  <input
                    id="mj-location"
                    className="input"
                    placeholder="Filled in from the posting"
                    maxLength={100}
                    value={form.location}
                    onChange={(e) => typeField("location", e.target.value)}
                  />
                </div>

                <div className="mj-field">
                  <label className="label" htmlFor="mj-joburl">
                    Link to the job{" "}
                    <span className="mj-opt">(optional, powers the Apply button)</span>
                  </label>
                  <input
                    id="mj-joburl"
                    className="input"
                    placeholder="https://..."
                    maxLength={2000}
                    value={form.url}
                    onChange={(e) => change({ url: e.target.value })}
                  />
                </div>

                {!canRate && (
                  <p className="mj-warn" role="alert">
                    You have used today's scores
                    {ratingsRemaining != null && ratingsRemaining < 9000
                      ? ` (${ratingsRemaining} left)`
                      : ""}
                    . Save the job now and score it when your allowance resets.
                  </p>
                )}

                <button
                  type="button"
                  onClick={handleRate}
                  disabled={loading || !canRate}
                  className="btn btn-primary mj-go"
                >
                  {loading ? (
                    <>
                      <Loader size={15} className="animate-spin" /> Scoring...
                    </>
                  ) : canRate ? (
                    "Score this job"
                  ) : (
                    "Out of scores for today"
                  )}
                </button>
              </>
            )}
          </div>
        ) : (
          <div className="mj-body">
            <div className="mj-job">
              <strong>{form.title}</strong>
              {form.company && <span>{form.company}</span>}
            </div>
            <div className="mj-score">
              <span className="mj-num">{result.score}</span>
              <span className="mj-of">/10</span>
              <div className="job-fit-meter" aria-hidden>
                {Array.from({ length: 10 }, (_, i) => (
                  <i key={i} className={i < result.score ? "is-on" : ""} />
                ))}
              </div>
            </div>
            <p className="mj-verdict">{result.verdict}</p>
            {result.work_rights_note && <p className="mj-warn">{result.work_rights_note}</p>}

            {result.matched_strengths.length > 0 && (
              <section className="mj-group">
                <h3>What fits</h3>
                <ul>
                  {result.matched_strengths.map((s, i) => (
                    <li key={i}>
                      <Check size={16} className="mj-ok" aria-hidden />
                      <span>{s}</span>
                    </li>
                  ))}
                </ul>
              </section>
            )}

            {result.gaps.length > 0 && (
              <section className="mj-group">
                <h3>Worth checking</h3>
                <ul>
                  {result.gaps.map((g, i) => (
                    <li key={i}>
                      <span className="mj-dash" aria-hidden>
                        !
                      </span>
                      <span>{tag(g)}</span>
                    </li>
                  ))}
                </ul>
              </section>
            )}

            <div className="mj-actions">
              <button type="button" onClick={onClose} className="btn btn-primary">
                Done
              </button>
              <button
                type="button"
                onClick={() => {
                  setResult(null);
                  setUrl("");
                  change(EMPTY);
                  hints.current = {};
                  source.current = {};
                  fetchedUrl.current = "";
                  lastRead.current = "";
                }}
                className="btn btn-secondary"
              >
                Add another
              </button>
            </div>
          </div>
        )}
      </div>
    </Overlay>
  );
}
