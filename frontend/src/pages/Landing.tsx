import { useState, type CSSProperties } from "react";
import { Link } from "react-router-dom";
import { APP_NAME } from "../config";
import { LogoMark } from "../components/Logo";
import "./landing.css";

// Public home page. The hero is what the product does: a job ad with the lines that matter marked,
// and beside each one what the CV says about it.

const SIGN_UP = "/login?mode=register";

/** A line of the ad. `note` is what the CV says about it; without one the line is not a request. */
type Line = { text: string; note?: string; have?: boolean; must?: boolean };
type Ad = {
  score: number;
  tone: "good" | "mid" | "low";
  title: string;
  company: string;
  pay: string;
  verdict: string;
  lines: Line[];
  chat: { q: string; a: string }[];
};

// Made-up jobs for the home page demo. Nothing here comes from a real person or posting.
const ADS: Ad[] = [
  {
    score: 8,
    tone: "good",
    title: "CRM Analyst",
    company: "Food producer, Dublin",
    pay: "\u20ac48,000 to \u20ac56,000, 2 days in office",
    verdict: "Worth applying. Every must-have is on your CV.",
    lines: [
      { text: "You will own our customer database and the emails that go out from it." },
      {
        text: "3+ years in CRM or lifecycle work",
        note: "4 years across two analytics jobs",
        have: true,
        must: true,
      },
      {
        text: "SQL and a BI tool",
        note: "SQL on CRM exports, Power BI dashboards",
        have: true,
        must: true,
      },
      { text: "Experience with Salesforce", note: "Not on your CV. You used HubSpot, say so." },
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
    company: "Retail company, Dublin",
    pay: "\u20ac50,000 to \u20ac60,000, 3 days in office",
    verdict: "Close. Strong on data, thin on paid social.",
    lines: [
      { text: "You will tell us which campaigns pay for themselves, and which do not." },
      {
        text: "3+ years in a marketing analytics role",
        note: "4 years across two analytics jobs",
        have: true,
        must: true,
      },
      { text: "Strong Excel and SQL", note: "SQL on CRM exports, weekly", have: true, must: true },
      {
        text: "A/B testing on paid social",
        note: "Not on your CV. You ran 30+ email tests, say so.",
      },
    ],
    chat: [
      {
        q: "Is the gap a deal breaker?",
        a: "No. It is a nice-to-have. Your email test results show the same skill, so put the numbers near the top of your CV.",
      },
      {
        q: "What should my CV lead with?",
        a: "The 30+ email tests, with what each one changed. It is the closest thing you have to what they ask for.",
      },
    ],
  },
  {
    score: 5,
    tone: "low",
    title: "Growth Analyst",
    company: "Travel startup, Dublin",
    pay: "\u20ac45,000 to \u20ac52,000, on site",
    verdict: "Weak match. Skip it unless you want a startup.",
    lines: [
      { text: "You will find out why people sign up and then never book a trip." },
      { text: "Product analytics (Mixpanel or Amplitude)", note: "Not on your CV.", must: true },
      { text: "5+ years of experience", note: "You have 4.", must: true },
      { text: "Strong Excel and SQL", note: "SQL on CRM exports, weekly", have: true },
    ],
    chat: [
      {
        q: "Should I apply anyway?",
        a: "I would not. Two must-haves are missing, and the role is on site five days a week.",
      },
      {
        q: "What would change that?",
        a: "Product analytics experience. A short project with Mixpanel would help most.",
      },
    ],
  },
];

const WHO_SEES = [
  {
    who: `${APP_NAME}`,
    gets: "The text of your CV, so we can score jobs against it.",
    never: "We do not keep the file you upload.",
  },
  {
    who: "AI providers, including OpenAI",
    gets: "Your CV text and the job text, to read, match and write.",
    never:
      "Your phone number and email address are removed before an AI model reads your CV to parse it.",
  },
  {
    who: "LangSmith, only if we switch on tracing",
    gets: "Timing, token counts, model names and record ids, to find faults in AI calls.",
    never: "It gets prompts and answers, which include your CV, only if we allow that.",
  },
  {
    who: "Job boards",
    gets: "Search words, like \u201cMarketing Data Analyst, Dublin\u201d.",
    never: "Never your CV or your name.",
  },
  {
    who: "Advertisers",
    gets: "Nothing. There are no ads and no tracking cookies.",
    never: "We never sell your data.",
  },
];

export function LandingPage() {
  const [sel, setSel] = useState(0);
  const [asked, setAsked] = useState<number | null>(0);
  const ad = ADS[sel];
  return (
    <div className="lp">
      <div className="lp-top">
        <header className="lp-nav lp-wrap">
          <Link to="/" className="home-brand">
            <LogoMark size={28} />
            {APP_NAME}
          </Link>
          <nav aria-label="Main">
            <a href="#how">How it works</a>
            <a href="#data">Your data</a>
            <Link to="/login">Sign in</Link>
            <Link to={SIGN_UP} className="btn lp-btn-quiet">
              Create account
            </Link>
          </nav>
        </header>

        <section className="lp-hero lp-wrap" aria-labelledby="home-title">
          <div className="lp-pitch">
            <h1 id="home-title">Read every job ad against your CV.</h1>
            <p>
              {APP_NAME} checks new jobs each morning against what you have actually done, line by
              line, and tells you which ones are worth your evening.
            </p>
            <div className="lp-cta-row">
              <Link to={SIGN_UP} className="btn lp-btn">
                Upload your CV
              </Link>
              <a href="#how" className="lp-link">
                See how it works
              </a>
            </div>
          </div>

          <figure className="lp-demo" aria-label="Interactive example with made-up jobs">
            <div className="lp-picks" role="group" aria-label="Example jobs">
              {ADS.map((a, i) => (
                <button
                  key={a.title}
                  type="button"
                  aria-pressed={i === sel}
                  onClick={() => {
                    setSel(i);
                    setAsked(0);
                  }}
                >
                  <b>{a.score}</b> {a.title}
                </button>
              ))}
            </div>
            <div className="lp-ad" key={ad.title}>
              <div className="lp-ad-head">
                <div>
                  <h2>{ad.title}</h2>
                  <p>
                    {ad.company}
                    <br />
                    {ad.pay}
                  </p>
                </div>
                <p className={`lp-score is-${ad.tone}`} aria-label={`Score ${ad.score} out of 10`}>
                  {ad.score}
                  <small>/10</small>
                </p>
              </div>
              <ul className="lp-lines">
                {ad.lines.map((l, i) =>
                  l.note ? (
                    <li key={l.text} style={{ "--i": i } as CSSProperties}>
                      <span>
                        <mark className={l.have ? "is-have" : "is-gap"}>{l.text}</mark>
                        {l.must && <small>Must have</small>}
                      </span>
                      <span className={`lp-note ${l.have ? "is-have" : "is-gap"}`}>{l.note}</span>
                    </li>
                  ) : (
                    <li key={l.text} className="is-plain">
                      {l.text}
                    </li>
                  ),
                )}
              </ul>
              <p className="lp-verdict">{ad.verdict}</p>
              <div className="lp-ask">
                {ad.chat.map((c, i) => (
                  <button
                    key={c.q}
                    type="button"
                    aria-pressed={asked === i}
                    onClick={() => setAsked(asked === i ? null : i)}
                  >
                    {c.q}
                  </button>
                ))}
                <p role="status">{asked !== null && ad.chat[asked].a}</p>
              </div>
            </div>
            <figcaption>Made-up jobs and a made-up CV. Pick one to see how it reads.</figcaption>
          </figure>
        </section>
      </div>

      <main>
        <section id="how" className="lp-wrap lp-section" aria-labelledby="home-how">
          <h2 id="home-how">From one CV to the jobs worth your time</h2>
          <ol className="lp-steps">
            <li>
              <h3>Upload your CV once</h3>
              <p>
                It takes two minutes. We fill in your role, skills and location, and you check them.
              </p>
              <dl className="lp-show" aria-label="Example: what we read from a CV">
                <div>
                  <dt>Role</dt>
                  <dd>Marketing Data Analyst</dd>
                </div>
                <div>
                  <dt>Skills</dt>
                  <dd>SQL, Power BI, HubSpot</dd>
                </div>
                <div>
                  <dt>Location</dt>
                  <dd>Dublin, Ireland</dd>
                </div>
              </dl>
            </li>
            <li>
              <h3>See your best matches first</h3>
              <p>
                Each morning we search Google for Jobs, which includes Indeed and LinkedIn listings,
                and company career boards. The best new matches are scored against your CV
                automatically, and you can score the rest yourself.
              </p>
              <ul className="lp-show" aria-label="Example: scored jobs">
                {ADS.map((a) => (
                  <li key={a.title}>
                    <b className={`is-${a.tone}`}>{a.score}</b> {a.title}
                  </li>
                ))}
              </ul>
            </li>
            <li>
              <h3>Apply with a CV made for that job</h3>
              <p>
                One tap writes a tailored CV and cover letter from what you have really done. Then
                track the reply.
              </p>
              <div
                className="lp-show lp-rewrite"
                aria-label="Example: one CV line, before and after"
              >
                <del>Responsible for email campaigns and reports</del>
                <ins>Ran 30+ email tests in HubSpot and reported the results in Power BI</ins>
              </div>
            </li>
          </ol>
        </section>

        <section id="data" className="lp-data" aria-labelledby="home-data-title">
          <div className="lp-wrap lp-section">
            <h2 id="home-data-title">Who sees your CV</h2>
            <dl className="lp-who">
              {WHO_SEES.map((w) => (
                <div key={w.who}>
                  <dt>{w.who}</dt>
                  <dd>{w.gets}</dd>
                  <dd>{w.never}</dd>
                </div>
              ))}
            </dl>
            <p className="lp-data-end">
              Download everything we hold as one file, or delete your CV or your whole account, at
              any time. <Link to="/privacy">Privacy policy</Link>{" "}
              <Link to="/cookies">Cookie policy</Link>
            </p>
          </div>
        </section>

        <section className="lp-final" aria-labelledby="home-final">
          <div className="lp-wrap">
            <h2 id="home-final">Your first matches can be ready in five minutes.</h2>
            <Link to={SIGN_UP} className="btn lp-btn">
              Upload your CV
            </Link>
          </div>
        </section>
      </main>

      <footer className="lp-footer lp-wrap">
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
      </footer>
    </div>
  );
}
