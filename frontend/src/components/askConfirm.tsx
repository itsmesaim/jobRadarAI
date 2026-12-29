import { HelpCircle } from "lucide-react";
import { createRoot } from "react-dom/client";
import { Modal, ModalActions } from "./Modal";

// In-app replacement for window.confirm: same await-a-boolean shape, styled
// like the rest of the app. Escape or a click outside counts as "no".
export function askConfirm(opts: {
  title: string;
  body: string;
  yes: string;
  no?: string;
}): Promise<boolean> {
  return new Promise((resolve) => {
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    const done = (answer: boolean) => {
      root.unmount();
      host.remove();
      resolve(answer);
    };
    root.render(
      <Modal
        titleId="ask-confirm-title"
        icon={HelpCircle}
        title={opts.title}
        subtitle={opts.body}
        zIndex={3000}
        onCancel={() => done(false)}
      >
        <ModalActions>
          <button type="button" className="btn btn-primary" autoFocus onClick={() => done(true)}>
            {opts.yes}
          </button>
          <button type="button" className="btn btn-secondary" onClick={() => done(false)}>
            {opts.no ?? "Cancel"}
          </button>
        </ModalActions>
      </Modal>,
    );
  });
}
