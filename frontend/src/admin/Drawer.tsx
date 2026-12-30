import type { ReactNode } from "react";
import { X } from "lucide-react";
import { Overlay } from "../components/Modal";

/** A panel on the right edge: the list stays in view behind it. */
export function Drawer({
  title,
  sub,
  onClose,
  children,
}: {
  title: string;
  sub?: ReactNode;
  onClose: () => void;
  children: ReactNode;
}) {
  return (
    <Overlay
      role="dialog"
      aria-modal="true"
      aria-label={title}
      onClick={onClose}
      onEscape={onClose}
      dim={0.4}
      padding={0}
      style={{ alignItems: "stretch", justifyContent: "flex-end" }}
    >
      <div onClick={(e) => e.stopPropagation()} className="usr-drawer">
        <header className="usr-head">
          <div>
            <h3>{title}</h3>
            {sub}
          </div>
          <button type="button" onClick={onClose} className="ad-btn" aria-label="Close">
            <X size={16} aria-hidden="true" />
          </button>
        </header>
        {children}
      </div>
    </Overlay>
  );
}
