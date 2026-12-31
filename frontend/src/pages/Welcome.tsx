import { useBrowserTimezone } from "../hooks/useBrowserTimezone";
import { Wizard } from "./welcome/Wizard";

/** /welcome: the first-time setup, on its own page. Not linked from anywhere yet. */
export function WelcomePage() {
  useBrowserTimezone(); // before the first CV upload starts the user's first day
  return (
    <div className="s2-welcome">
      <Wizard />
    </div>
  );
}
