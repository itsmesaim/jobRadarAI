import { Link } from "react-router-dom";
import { LegalSection, LegalShell } from "../components/LegalShell";
import { APP_NAME, CONTACT_EMAIL } from "../config";

export function TermsPage() {
  return (
    <LegalShell title="Terms of Service">
      <LegalSection title="1. Acceptance of these terms">
        <p>
          By creating an account or using {APP_NAME}, you agree to these Terms and our{" "}
          <Link to="/privacy" style={{ color: "var(--accent)" }}>
            Privacy Policy
          </Link>{" "}
          and{" "}
          <Link to="/cookies" style={{ color: "var(--accent)" }}>
            Cookie Policy
          </Link>
          . If you don't agree, don't use the service.
        </p>
      </LegalSection>

      <LegalSection title={`2. What ${APP_NAME} does`}>
        <p>
          {APP_NAME} crawls third-party job boards, rates listings against your CV using AI, can
          generate a tailored CV and cover letter PDF from your CV, lets you chat about each job
          (rating explanations, CV/cover tips, form-question drafts, and proposing additions to your
          CV you review before they save), and helps you track applications on a Kanban board. It
          does not apply to jobs for you. It does not guarantee interviews or offers.
        </p>
      </LegalSection>

      <LegalSection title="3. Your account">
        <p>
          You must provide accurate information and keep your login credentials confidential. You
          are responsible for activity under your account. You can turn on two-step sign-in in
          Settings, and we recommend it. Keep your recovery codes safe: without them and your
          authenticator, we may be unable to restore access. You must be old enough to enter this
          agreement in your jurisdiction.
        </p>
      </LegalSection>

      <LegalSection title="4. Listings, scores, and generated documents are not guarantees">
        <p>
          Job listings come from third-party APIs (Jooble, Indeed/JobsAPI, JSearch) and company
          career boards and may be incomplete, outdated, or wrong. We do not verify them. Fit
          scores, gaps, tips, and apply-pack CVs and letters are automated suggestions, not
          professional, immigration, or legal advice. Always read the original listing. Generated
          documents must only contain experience you actually have.
        </p>
      </LegalSection>

      <LegalSection title="5. Credits and usage limits">
        <p>
          AI features run on a credit allowance. Each action uses credits based on what the AI model
          costs to run, and you can see what is left in Settings. Free accounts get a daily and a
          monthly allowance, and there are daily limits on searches, ratings and tailored CVs. We
          can change these limits and how credits are counted as the service changes. You can ask
          for more credits through the in-app support form. If an AI call fails, the credits for it
          are returned.
        </p>
      </LegalSection>

      <LegalSection title="6. Acceptable use">
        <p>You agree not to:</p>
        <ul style={{ margin: "8px 0 0", paddingLeft: 20, display: "grid", gap: 6 }}>
          <li>Scrape, resell, or redistribute job data from {APP_NAME} at scale.</li>
          <li>Bypass rate limits, quotas, or authentication.</li>
          <li>Upload a CV or content that is not yours or that infringes someone else's rights.</li>
          <li>Use the service for any unlawful purpose.</li>
        </ul>
      </LegalSection>

      <LegalSection title="7. Your content">
        <p>
          You keep ownership of your CV, anything you upload, and anything you type in job chat. By
          uploading or sending it, you allow us to process it (including sending relevant portions
          to an AI provider, as described in the Privacy Policy) solely to provide the service to
          you. A CV addition proposed in chat is only saved after you explicitly Accept it, and like
          the rest of your CV, must be truthful, not invented or exaggerated experience.
        </p>
      </LegalSection>

      <LegalSection title="8. Termination">
        <p>
          You may delete your account at any time from Settings. That permanently removes your
          account, CV, and job data from our database. Operational server logs are separate; see the
          Privacy Policy. We may suspend or terminate accounts that violate these terms or abuse the
          service.
        </p>
      </LegalSection>

      <LegalSection title="9. Disclaimer of warranties">
        <p>
          {APP_NAME} is provided "as is" and "as available," without warranties of any kind. We do
          not warrant that the service will be uninterrupted or error-free, or that matches,
          ratings, or generated documents will be accurate.
        </p>
      </LegalSection>

      <LegalSection title="10. Limitation of liability">
        <p>
          To the fullest extent permitted by law, {APP_NAME} and its operator are not liable for
          indirect, incidental, or consequential damages from your use of the service, including
          missed opportunities or reliance on AI-generated content.
        </p>
      </LegalSection>

      <LegalSection title="11. Changes to these terms">
        <p>
          We may update these terms as the product changes. Material changes update the date at the
          top of this page. Continued use after a change means you accept the revised terms.
        </p>
      </LegalSection>

      <LegalSection title="12. Contact">
        <p>
          Questions? Email{" "}
          <a href={`mailto:${CONTACT_EMAIL}`} style={{ color: "var(--accent)" }}>
            {CONTACT_EMAIL}
          </a>
          .
        </p>
      </LegalSection>
    </LegalShell>
  );
}
