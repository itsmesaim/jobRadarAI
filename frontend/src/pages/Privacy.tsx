import { Link } from "react-router-dom";
import { LegalSection, LegalShell } from "../components/LegalShell";
import { APP_NAME, CONTACT_EMAIL } from "../config";

export function PrivacyPage() {
  return (
    <LegalShell title="Privacy Policy">
      <LegalSection title="Who we are">
        <p>
          {APP_NAME} ("we", "us") is a job-search tool. It crawls job boards, rates listings against
          your CV using AI, can generate a tailored CV and cover letter PDF, and helps you track
          applications. This policy explains what personal data we collect, why, and the rights you
          have over it.
        </p>
      </LegalSection>

      <LegalSection title="Information we collect">
        <p style={{ marginBottom: 10 }}>
          <strong style={{ color: "var(--text)" }}>Account data:</strong> name, email, and a bcrypt
          hash of your password. We never store the password itself.
        </p>
        <p style={{ marginBottom: 10 }}>
          <strong style={{ color: "var(--text)" }}>CV data:</strong> when you upload a CV (PDF,
          Word, ODT, text, or TeX), we extract text and use AI to produce a structured breakdown
          (skills, experience, projects, education, links). We store the extracted text and
          structured data, not the original file.
        </p>
        <p style={{ marginBottom: 10 }}>
          <strong style={{ color: "var(--text)" }}>Preferences:</strong> target roles, locations,
          salary, key skills, visa/work authorization, work mode, timezone, flagship projects/jobs
          you mark, about-me notes, and which AI models you picked for rating, apply packs, and CV
          parsing.
        </p>
        <p style={{ marginBottom: 10 }}>
          <strong style={{ color: "var(--text)" }}>Activity data:</strong> job listings crawled for
          you, AI fit scores, strengths, gaps, tailoring tips, rating feedback you leave, Kanban
          status, the reason you give when you hide a job, and cached apply-pack content (tailored
          CV and cover letter text) until you re-rate that job or replace your CV.
        </p>
        <p style={{ marginBottom: 10 }}>
          <strong style={{ color: "var(--text)" }}>AI usage records:</strong> for each AI call we
          keep the model name, token counts, the credits it cost and the time, so we can show you
          what you have left and see what the service costs to run. These records do not contain
          your CV or the text of your messages.
        </p>
        <p style={{ marginBottom: 10 }}>
          <strong style={{ color: "var(--text)" }}>Two-step sign-in:</strong> if you turn it on, we
          store your authenticator secret encrypted, and your recovery codes as one-way hashes. We
          cannot read either back to you.
        </p>
        <p style={{ marginBottom: 10 }}>
          <strong style={{ color: "var(--text)" }}>Messages to us:</strong> if you send a bug
          report, question or request through the in-app support form, we store the message with
          your name, email and account id so we can reply.
        </p>
        <p>
          <strong style={{ color: "var(--text)" }}>Job chat:</strong> each job has its own
          conversation thread, stored per job and per user, so it's there when you come back. If you
          mention a project, role, or skill in chat and choose to add it to your CV, we store that
          addition on your CV data the same as anything typed in Settings.
        </p>
      </LegalSection>

      <LegalSection title="How we use your data">
        <p>
          We use your CV and preferences to search job boards, score listings, and generate
          tailoring tips and apply-pack documents for you. Account data is used to sign you in and
          run the service. We do not sell your data, and we do not use it for advertising.
        </p>
      </LegalSection>

      <LegalSection title="Protecting your contact details from AI providers">
        <p>
          When your CV is parsed, we redact phone number and email before sending the text to an AI
          provider. Real contact details are restored locally into your stored CV so generated
          documents can still show them.
        </p>
      </LegalSection>

      <LegalSection title="Job chat and changes to your CV">
        <p style={{ marginBottom: 10 }}>
          Each job's chat is scoped to that role: rating explanations, CV/cover tips, and employer
          form questions. Messages that need an AI reply are sent to the AI provider you've picked
          (or the app default) along with the job description and your CV context, fenced so pasted
          job text can't be read as instructions. Simple replies (greetings, thanks, product FAQ)
          are answered locally without any AI call.
        </p>
        <p>
          If you tell chat about a project, role, or skill, it proposes the exact addition as a
          card, you can edit the details, and nothing is written to your CV until you tap Accept.
          Choosing "Keep chat-only" discards the proposal.
        </p>
      </LegalSection>

      <LegalSection title="Third parties we share data with">
        <ul style={{ margin: 0, paddingLeft: 20, display: "grid", gap: 8 }}>
          <li>
            <strong style={{ color: "var(--text)" }}>
              JSearch (Google for Jobs, via OpenWeb Ninja):
            </strong>{" "}
            receive search terms from your job preferences. They do not receive your CV or identity.
            Company career boards you add (Greenhouse, Lever, Ashby) are public feeds and receive
            nothing about you.
          </li>
          <li>
            <strong style={{ color: "var(--text)" }}>AI providers:</strong> the model you pick in
            Settings for CV parsing, job rating, or apply packs receives the CV/job text needed for
            that step (contact details redacted for parsing). OpenAI, outside the EU, also receives
            CV and job text to create similarity embeddings for a fast pre-filter, even if you
            picked another provider for rating. Where a provider processes data outside the EU, the
            model list in Settings says so next to the model name.
          </li>
          <li>
            <strong style={{ color: "var(--text)" }}>Nodion (DeepSeek models):</strong> requests for
            a DeepSeek model go through Nodion&apos;s gateway, which passes them to model providers
            in the EU. Nodion lists those providers on the page for each model. DeepSeek itself does
            not receive them.
          </li>
          <li>
            <strong style={{ color: "var(--text)" }}>LangSmith (optional):</strong> if the operator
            turns on tracing, it receives call timing, token counts, model names and record ids. It
            receives prompts and answers only if the operator allows that.
          </li>
          <li>
            <strong style={{ color: "var(--text)" }}>MongoDB:</strong> stores account, CV,
            preference, and job data described above.
          </li>
        </ul>
      </LegalSection>

      <LegalSection title="Where your data is stored and processed">
        <p>
          Our app servers and database run in the EU (Lauterbourg, France). If you pick an AI
          provider outside the EU, that party processes the data they receive. Switching an AI
          provider in Settings requires your confirmation.
        </p>
      </LegalSection>

      <LegalSection title="Data retention">
        <p>
          We keep your data for as long as your account exists. Deleting your account removes your
          user record, every job listing tied to it and your search history from our database
          immediately. That cannot be undone.
        </p>
        <p>
          We keep the records of payments and AI use for bookkeeping, under an account id only:
          amounts, credits, token counts and dates, without your name or email address.
        </p>
        <p>
          Server operational logs (account ids and error types, not email addresses) rotate out
          within 30 days. If an operator resets your two-step sign-in, the reset is recorded with
          your account id and the time. Those logs are not the database and are not wiped by account
          deletion, but they expire on their own.
        </p>
      </LegalSection>

      <LegalSection title="Your rights">
        <p>
          You can export everything we hold, delete only your CV, or delete the whole account from{" "}
          <strong style={{ color: "var(--text)" }}>Settings, Account</strong>. In the EU/EEA or UK
          these are your GDPR rights of access, portability, and erasure.
        </p>
      </LegalSection>

      <LegalSection title="Security">
        <p>
          Passwords are hashed with bcrypt. Sessions use a signed access token. You can add a
          6-digit authenticator code to your sign-in in Settings, and the operator account must use
          one. Wrong codes are rate limited, and five wrong codes lock the code step for ten
          minutes. Admin tools are limited to the configured operator account.
        </p>
      </LegalSection>

      <LegalSection title="Cookies and tracking">
        <p style={{ marginBottom: 10 }}>
          {APP_NAME} does not set advertising or analytics cookies. The public landing page loads no
          third-party scripts. Fonts and JavaScript are self-hosted.
        </p>
        <p>
          After you sign in, your session token, theme and a few interface choices (setup tour
          progress, dismissed reminders) sit in your browser's local storage, not in cookies. Only
          the session token is sent, and only to our API. See the{" "}
          <Link to="/cookies" style={{ color: "var(--accent)" }}>
            Cookie Policy
          </Link>
          .
        </p>
      </LegalSection>

      <LegalSection title="Changes to this policy">
        <p>
          If this policy changes in a material way, we update the date at the top. Continued use
          after a change means you accept the revised policy.
        </p>
      </LegalSection>

      <LegalSection title="Contact">
        <p>
          Questions about this policy or your data? Email{" "}
          <a href={`mailto:${CONTACT_EMAIL}`} style={{ color: "var(--accent)" }}>
            {CONTACT_EMAIL}
          </a>
          .
        </p>
      </LegalSection>
    </LegalShell>
  );
}
