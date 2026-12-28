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
  const [form, setForm] = useState({
    title: "",
    company: "",
    url: "",
    jd_text: "",
  });
  const [loading, setLoading] = useState(false);
  const [result, setResult] = useState<RatingResult | null>(null);
  const [reading, setReading] = useState(false);
  const [hints, setHints] = useState<{
    location: string;
    salary_text: string;
    visa: "" | "offered" | "not_offered";
  }>({ location: "", salary_text: "", visa: "" });
  const lastRead = useRef("");

  // Escape closes it, like a click outside the card.
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && onClose();
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  // Fill title/company/etc. from the pasted page. Once per distinct text, and only
  // empty fields, so nothing the user typed gets overwritten.
  const readPasted = async (text: string) => {
    const t = text.trim();
    if (t.length < 200 || t === lastRead.current) return;
    lastRead.current = t;
    setReading(true);
    try {
      const d = await jobsApi.parseText(t);
      setForm((f) => ({ ...f, title: f.title || d.title, company: f.company || d.company }));
      setHints({ location: d.location, salary_text: d.salary_text, visa: d.visa });
    } catch {
      // Extraction is a convenience; the user can still type the fields.
    } finally {
      setReading(false);
    }
  };

  const handleScrape = async () => {
    if (!url.trim()) {
      toast.error("Enter a URL");
      return;
    }
    setScraping(true);
    try {
      const data = await scrapeApi.fetchJobFromUrl(url);
      setForm((f) => ({
        ...f,
        url,
        jd_text: data.text,
        title: f.title || data.title.split("|")[0].trim().slice(0, 80),
      }));
      setTab("paste");
      toast.success("Job details fetched, review and rate");
    } catch {
      toast.error("Could not open that link. Paste the job description instead.");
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
    if (!form.title || !form.company || !form.jd_text) {
      toast.error("Add the job title, company and job description");
      return;
    }
    if (form.url.trim() && !/^https?:\/\//i.test(form.url.trim())) {
      toast.error("Job URL must start with http:// or https://");
      return;
    }
    setLoading(true);
    try {
      const res = (await jobsApi.addManual({
        ...form,
        location: hints.location,
        salary_text: hints.salary_text,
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

  const tag = (g: string) => g.replace(/^\s*\[(Essential|Preferred)\]\s*/i, "");

  return (
    <Overlay
      dim={0.45}
      blur
      role="dialog"
      aria-modal="true"
      aria-labelledby="mj-title"
      onClick={onClose}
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
                    onChange={(e) => setForm({ ...form, jd_text: e.target.value })}
                    onPaste={(e) => {
                      const pasted = e.clipboardData.getData("text");
                      if (pasted) window.setTimeout(() => void readPasted(pasted), 0);
                    }}
                    onBlur={() => void readPasted(form.jd_text)}
                  />
                  <p className="mj-hint">
                    {reading ? "Reading the posting..." : `${form.jd_text.length} characters`}
                  </p>
                </div>

                {(hints.salary_text || hints.location || hints.visa) && (
                  <div className="mj-chips">
                    {hints.location && <span className="mj-chip">{hints.location}</span>}
                    {hints.salary_text && <span className="mj-chip">{hints.salary_text}</span>}
                    {hints.visa === "not_offered" && (
                      <span className="mj-chip">Says no visa sponsorship</span>
                    )}
                    {hints.visa === "offered" && (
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
                      onChange={(e) => setForm({ ...form, title: e.target.value })}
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
                      onChange={(e) => setForm({ ...form, company: e.target.value })}
                    />
                  </div>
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
                    onChange={(e) => setForm({ ...form, url: e.target.value })}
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
                  setForm({ title: "", company: "", url: "", jd_text: "" });
                  setHints({ location: "", salary_text: "", visa: "" });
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
