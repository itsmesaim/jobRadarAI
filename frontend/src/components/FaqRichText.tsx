import type { ReactNode } from "react";

/** Render FAQ / help text: **bold**, https links, clean bullets. No raw markdown noise. */
export function FaqRichText({ text }: { text: string }) {
  const cleaned = (text || "")
    .replace(/\u2014|\u2013/g, "-") // em/en dash -> hyphen
    .replace(/^\s*[\*\-]\s+/gm, "• "); // markdown * / - bullets -> bullet

  const lines = cleaned.split("\n");
  return (
    <div className="faq-rich">
      {lines.map((line, i) => (
        <div key={i} className={`faq-rich-line${line.trim().startsWith("•") ? " is-bullet" : ""}`}>
          {renderInline(line || "\u00A0", i)}
        </div>
      ))}
    </div>
  );
}

/** A link always says where it goes: unless the label already starts with the real host,
 * the host is added after it. Model text can be steered by a job post. */
function renderLink(href: string, label: string, key: string): ReactNode {
  let host: string;
  try {
    host = new URL(href).host; // the real one: no "name@" prefix, look-alikes in punycode
  } catch {
    return label;
  }
  const shown = label.replace(/^https?:\/\//, "").toLowerCase();
  const honest = shown === host || ["/", "?", "#"].some((end) => shown.startsWith(host + end));
  const sameTarget = shown === host || href.toLowerCase().endsWith(`//${shown}`);
  return (
    <a
      key={key}
      href={href}
      target="_blank"
      rel="noopener noreferrer"
      className="faq-rich-link"
      onClick={(e) => e.stopPropagation()}
    >
      {honest && sameTarget ? label : `${label} (${host})`}
    </a>
  );
}

function renderInline(line: string, lineKey: number): ReactNode[] {
  const nodes: ReactNode[] = [];
  // [label](url) or bare https://
  const tokenRe = /(\*\*(.+?)\*\*|\[([^\]]+)\]\((https?:\/\/[^)\s]+)\)|(https?:\/\/[^\s<]+))/g;
  let last = 0;
  let m: RegExpExecArray | null;
  let k = 0;
  while ((m = tokenRe.exec(line))) {
    if (m.index > last) nodes.push(line.slice(last, m.index));
    if (m[2]) {
      nodes.push(
        <strong key={`${lineKey}-b-${k++}`} className="faq-rich-strong">
          {m[2]}
        </strong>,
      );
    } else if (m[3] && m[4]) {
      nodes.push(renderLink(m[4], m[3], `${lineKey}-a-${k++}`));
    } else if (m[5]) {
      const href = m[5].replace(/[.,;:!?)]+$/, "");
      nodes.push(renderLink(href, href.replace(/^https?:\/\//, ""), `${lineKey}-u-${k++}`));
    }
    last = m.index + m[0].length;
  }
  if (last < line.length) nodes.push(line.slice(last));
  if (!nodes.length) nodes.push(line);
  return nodes;
}
