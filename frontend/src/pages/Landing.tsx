import { useState } from "react";
import { Link } from "react-router-dom";
import { APP_NAME } from "../config";
import { LogoMark } from "../components/Logo";

// Public home page. The hero is the product: a made-up job list and one job read line by line
// against a CV, drawn with the same tokens as the real app.

const SIGN_UP = "/login?mode=register";

type Tone = "good" | "mid" | "low";
type Check = { level: string; text: string; have: boolean; note: string };
type Job = {
  score: number;
  tone: Tone;
  title: string;
  meta: string;
  pay: string;
  verdict: string;
  checks: Check[];
  chat: { q: string; a: string }[];
};

// Made-up jobs for the home page demo. Nothing here comes from a real person or posting.
const JOBS: Job[] = [
  {
    score: 8,
    tone: "good",
    title: "CRM Analyst",
    meta: "Food producer, Dublin, hybrid",
    pay: "Hybrid, 2 days in office. \u20ac48,000 to \u20ac56,000",
    verdict: "Worth applying. Every must-have is on your CV; one nice-to-have is not.",
    checks: [
      {
        level: "Must have",
        text: "3+ years in CRM or lifecycle work",
        have: true,
        note: "4 years across two analytics jobs",
      },
      {
        level: "Must have",
        text: "SQL and a BI tool",
        have: true,
        note: "SQL on CRM exports, Power BI dashboards",
      },
      {
        level: "Nice to have",
        text: "Experience with Salesforce",
        have: false,
        note: "Not on your CV. You used HubSpot, say so.",
      },
    ],
    chat: [
      {
        q: "Should I mention HubSpot?",
        a: "Yes. The ad says Salesforce but asks for any major CRM. Lead your summary with the HubSpot work.",
      },
      {
        q: "What would they ask at interview?",
        a: "Expect a question on how you segmented a list and what changed after. Your CRM export work is the story to tell.",
      },
    ],
  },
  {
    score: 7,
    tone: "mid",
    title: "Marketing Data Analyst",
    meta: "Retail company, Dublin, hybrid",
    pay: "Hybrid, 3 days in office. \u20ac50,000 to \u20ac60,000",
    verdict: "Close. Strong on the data side, thin on paid social.",
    checks: [
      {
        level: "Must have",
        text: "3+ years in a marketing analytics role",
        have: true,
        note: "4 years across two analytics jobs",
      },
      {
        level: "Must have",
        text: "Strong Excel and SQL",
        have: true,
        note: "SQL on CRM exports, weekly",
      },
      {
        level: "Nice to have",
        text: "A/B testing on paid social",
        have: false,
        note: "Not on your CV. You ran 30+ email tests, say so.",
      },
    ],
    chat: [
      {
        q: "Is the gap a deal breaker?",
        a: "No. It is a nice-to-have. Your email test results show the same skill, so put the numbers near the top of your CV.",
      },
      {
        q: "Is the salary fair?",
        a: "The range is in line with similar Dublin roles in this posting set. The top of it needs the paid social experience.",
      },
    ],
  },
  {
    score: 7,
    tone: "mid",
    title: "Lifecycle Marketing Lead",
    meta: "Fintech, remote in Ireland",
    pay: "Remote in Ireland. \u20ac62,000 to \u20ac72,000",
    verdict: "Worth a look. The seniority is a stretch.",
    checks: [
      {
        level: "Must have",
        text: "Led a lifecycle programme end to end",
        have: false,
        note: "You ran campaigns, not the programme. Frame it that way.",
      },
      {
        level: "Must have",
        text: "SQL and a BI tool",
        have: true,
        note: "SQL on CRM exports, Power BI dashboards",
      },
      {
        level: "Nice to have",
        text: "Fintech or regulated industry",
        have: false,
        note: "Not on your CV.",
      },
    ],
    chat: [
      {
        q: "Am I senior enough?",
        a: "On paper it is a stretch: they want programme ownership. Apply only if you can show you owned a full campaign calendar.",
      },
      {
        q: "How do I cover the gap?",
        a: "Name one programme you ran from brief to results, with the numbers, and say what you would own on day one.",
      },
    ],
  },
  {
    score: 6,
    tone: "low",
    title: "Insights Analyst",
    meta: "Media agency, Cork, remote",
    pay: "Remote. \u20ac42,000 to \u20ac48,000",
    verdict: "Possible. A step sideways on pay.",
    checks: [
      {
        level: "Must have",
        text: "Survey or panel data experience",
        have: false,
        note: "Not on your CV.",
      },
      {
        level: "Must have",
        text: "Reporting in Excel or Power BI",
        have: true,
        note: "Dashboards for 12 regional managers",
      },
    ],
    chat: [
      {
        q: "Is it worth my evening?",
        a: "Only if you want to move into research. The pay is lower and one must-have is missing.",
      },
      {
        q: "What is missing?",
        a: "Survey or panel data work. If you have done any, even at university, add it.",
      },
    ],
  },
  {
    score: 5,
    tone: "low",
    title: "Growth Analyst",
    meta: "Travel startup, Dublin",
    pay: "On site. \u20ac45,000 to \u20ac52,000",
    verdict: "Weak match. Skip unless you want a startup.",
    checks: [
      {
        level: "Must have",
        text: "Product analytics (Mixpanel or Amplitude)",
        have: false,
        note: "Not on your CV.",
      },
      { level: "Must have", text: "5+ years of experience", have: false, note: "You have 4." },
    ],
    chat: [
      {
        q: "Should I apply anyway?",
        a: "I would not. Two must-haves are missing, and the role is on site five days a week.",
      },
      {
        q: "What would change that?",
        a: "Product analytics experience. A short project with Mixpanel would move this to a 7.",
      },
    ],
  },
];

const STEPS = [
  {
    title: "Upload your CV",
    body: "Two minutes. We read it once and fill in your role, skills and location. You check them.",
  },
  {
    title: "Get your matches each morning",
    body: "We search Jooble, Google for Jobs (which includes Indeed and LinkedIn listings) and company career boards for you and score every job against your CV, best first.",
  },
  {
    title: "Apply with a CV made for that job",
    body: "One tap writes a tailored CV and cover letter from what you have really done. Then track the reply.",
  },
];

const DATA_FACTS = [
  {
    title: "We keep the text, not the file",
    body: "We store the text of your CV, not the file you upload.",
  },
  {
    title: "Your phone and email stay out of the AI",
    body: "Your phone number and email address are removed from your CV before an AI model reads it to parse it.",
  },
  {
    title: "Job boards get search words only",
    body: "Job boards see things like \u201cMarketing Data Analyst, Dublin\u201d. Never your CV or your name.",
  },
  {
    title: "Where the AI runs",
    body: "Your CV and job text go to AI providers, including OpenAI for matching. The Privacy page lists who receives what.",
  },
  {
    title: "Yours to take or delete",
    body: "Download everything we hold as one file, or delete your CV or your whole account at any time. No ads, no tracking cookies, and we never sell your data.",
  },
];

export function LandingPage() {
  const [sel, setSel] = useState(0);
  const [asked, setAsked] = useState<number | null>(null);
  const job = JOBS[sel];
  const pick = (i: number) => {
    setSel(i);
    setAsked(null);
  };
  return (
    <div className="home">
      <header className="home-nav">
        <Link to="/" className="home-brand">
          <LogoMark size={28} />
          {APP_NAME}
        </Link>
        <nav aria-label="Main" className="home-nav-links">
          <a href="#how">How it works</a>
          <a href="#data">Your data</a>
          <Link to="/login">Sign in</Link>
          <Link to={SIGN_UP} className="btn btn-primary home-nav-cta">
            Create account
          </Link>
        </nav>
      </header>

      <main>
        <section className="home-hero" aria-labelledby="home-title">
          <h1 id="home-title">Read every job ad against your CV.</h1>
          <p className="home-lead">
            {APP_NAME} checks new jobs each morning against what you have actually done, line by
            line, and tells you which ones are worth your evening.
          </p>
          <div className="home-cta-row">
            <Link to={SIGN_UP} className="btn btn-primary home-cta">
              Upload your CV
            </Link>
            <a href="#how" className="btn home-cta home-cta-ghost">
              See how it works
            </a>
          </div>

          <figure className="home-stage" aria-label="Interactive example with made-up jobs">
            <div className="home-win">
              <div className="home-win-bar">
                <span aria-hidden />
                <span aria-hidden />
                <span aria-hidden />
                <em>Example with made-up jobs. Click around.</em>
              </div>
              <div className="home-app">
                <ul className="home-list" aria-label="Jobs">
                  {JOBS.map((j, i) => (
                    <li key={j.title}>
                      <button
                        type="button"
                        className={i === sel ? "is-sel" : ""}
                        aria-pressed={i === sel}
                        onClick={() => pick(i)}
                      >
                        <span className={`home-score is-${j.tone}`}>{j.score}</span>
                        <span>
                          <strong>{j.title}</strong>
                          <small>{j.meta}</small>
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
                <div className="home-detail" key={job.title}>
                  <div className="home-detail-head">
                    <div>
                      <h2>{job.title}</h2>
                      <p>{job.pay}</p>
                    </div>
                    <p className={`home-big-score is-${job.tone}`}>
                      {job.score}
                      <small>/10</small>
                    </p>
                  </div>
                  <p className="home-verdict">
                    <strong>{job.verdict.split(". ")[0]}.</strong>{" "}
                    {job.verdict.split(". ").slice(1).join(". ")}
                  </p>
                  <ul className="home-checks">
                    {job.checks.map((c) => (
                      <li key={c.text}>
                        <span className="home-check-level">{c.level}</span>
                        <span>{c.text}</span>
                        <span className={c.have ? "is-have" : "is-gap"}>
                          {c.have ? "\u2713" : "\u2013"} {c.note}
                        </span>
                      </li>
                    ))}
                  </ul>
                  <div className="home-ask">
                    <p className="home-ask-label">Ask about this job</p>
                    <div className="home-ask-chips">
                      {job.chat.map((c, i) => (
                        <button
                          key={c.q}
                          type="button"
                          className={asked === i ? "is-on" : ""}
                          onClick={() => setAsked(i)}
                        >
                          {c.q}
                        </button>
                      ))}
                    </div>
                    {asked !== null && (
                      <p className="home-ask-answer" role="status">
                        {job.chat[asked].a}
                      </p>
                    )}
                  </div>
                </div>
              </div>
              <div className="home-win-foot">
                <span>This is made-up data. Your own CV gives your own scores.</span>
                <Link to="/login" className="btn home-win-signin">
                  Sign in
                </Link>
                <Link to={SIGN_UP} className="btn btn-primary home-win-signup">
                  Try it with your CV
                </Link>
              </div>
            </div>
          </figure>
        </section>

        <section id="how" className="home-section" aria-labelledby="home-how">
          <div className="home-inner">
            <h2 id="home-how" className="home-h2">
              How it works
            </h2>
            <ol className="home-steps">
              {STEPS.map((s) => (
                <li key={s.title}>
                  <h3>{s.title}</h3>
                  <p>{s.body}</p>
                </li>
              ))}
            </ol>
          </div>
        </section>

        <section id="data" className="home-section" aria-labelledby="home-data-title">
          <div className="home-inner home-data-wrap">
            <div>
              <h2 id="home-data-title" className="home-h2">
                Where your CV goes
              </h2>
              <p className="home-data-lead">
                The full list, not just the good parts. Read it before you sign up.
              </p>
              <p className="home-data-links">
                <Link to="/privacy">Read the privacy policy</Link>
                <Link to="/cookies">Cookie policy</Link>
              </p>
            </div>
            <div className="home-data-grid">
              {DATA_FACTS.map((f) => (
                <div key={f.title}>
                  <h3>{f.title}</h3>
                  <p>{f.body}</p>
                </div>
              ))}
            </div>
          </div>
        </section>

        <section className="home-section home-final" aria-labelledby="home-final">
          <div className="home-inner">
            <h2 id="home-final" className="home-h2 home-h2-big">
              Your first matches can be ready in five minutes.
            </h2>
            <Link to={SIGN_UP} className="btn btn-primary home-cta">
              Upload your CV
            </Link>
          </div>
        </section>
      </main>

      <footer className="home-footer">
        <div className="home-inner home-footer-row">
          <span className="home-foot-brand">
            <LogoMark size={20} />
            {APP_NAME}
          </span>
          <nav aria-label="Legal">
            <Link to="/privacy">Privacy</Link>
            <Link to="/terms">Terms</Link>
            <Link to="/cookies">Cookies</Link>
            <Link to="/login">Sign in</Link>
          </nav>
        </div>
      </footer>
    </div>
  );
}
