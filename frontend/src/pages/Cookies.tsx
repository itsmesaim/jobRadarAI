import { Link } from "react-router-dom";
import { LegalSection, LegalShell } from "../components/LegalShell";
import { APP_NAME } from "../config";

export function CookiesPage() {
  return (
    <LegalShell title="Cookie Policy">
      <LegalSection title="What we use">
        <p>
          {APP_NAME} does not use advertising cookies, analytics cookies, or tracking pixels. The
          public site does not load third-party scripts.
        </p>
      </LegalSection>

      <LegalSection title="Local storage, not cookies">
        <p>
          After you sign in, your session token, theme preference and a few interface choices (setup
          tour progress, dismissed reminders) are stored in your browser's local storage. Only the
          session token is sent, and only to our API. Clearing site data in your browser signs you
          out.
        </p>
      </LegalSection>

      <LegalSection title="More detail">
        <p>
          See the{" "}
          <Link to="/privacy" style={{ color: "var(--accent)" }}>
            Privacy Policy
          </Link>{" "}
          for what we store and who we share it with, and the{" "}
          <Link to="/terms" style={{ color: "var(--accent)" }}>
            Terms of Service
          </Link>{" "}
          for use of the product.
        </p>
      </LegalSection>
    </LegalShell>
  );
}
