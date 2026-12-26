import type { ReactNode } from "react";
import { ReadyChip } from "./ReadyChip";
import { SETTINGS_SECTIONS, type SectionId } from "./sections";

/** The frame: a left menu on desktop, and on a phone the list of sections with each one
 *  opening as its own screen (back link on top). `section` null means the list on a phone;
 *  the desktop menu then highlights the first section and the page shows its content. */
export function SettingsShell({
  section,
  onSelect,
  missing = 0,
  onFinishSetup,
  summaries = {},
  children,
}: {
  section: SectionId | null;
  onSelect: (id: SectionId | null) => void;
  missing?: number;
  onFinishSetup?: () => void;
  summaries?: Partial<Record<SectionId, string>>;
  children: ReactNode;
}) {
  const active = section ?? SETTINGS_SECTIONS[0].id;
  return (
    <div className={`s2-page ${section ? "has-section" : "no-section"}`}>
      <nav className="s2-nav" aria-label="Settings sections">
        {SETTINGS_SECTIONS.map((s) => (
          <button
            key={s.id}
            type="button"
            className={s.id === active ? "on" : ""}
            aria-current={s.id === active ? "page" : undefined}
            onClick={() => onSelect(s.id)}
          >
            {s.label}
          </button>
        ))}
      </nav>
      <main className="s2-main">
        <div className="s2-head">
          <h1>Settings</h1>
          <ReadyChip missing={missing} onClick={onFinishSetup} />
        </div>
        <p className="s2-sub">Your details at a glance. Click Edit on a row to change it.</p>
        <div className="s2-list">
          {SETTINGS_SECTIONS.map((s) => (
            <button key={s.id} type="button" onClick={() => onSelect(s.id)}>
              <span>
                {s.label}
                <small>{summaries[s.id] ?? s.blurb}</small>
              </span>
              <span aria-hidden="true">&rsaquo;</span>
            </button>
          ))}
        </div>
        <div className="s2-section">
          <button type="button" className="s2-back" onClick={() => onSelect(null)}>
            &lsaquo; Settings
          </button>
          {children}
        </div>
      </main>
    </div>
  );
}
