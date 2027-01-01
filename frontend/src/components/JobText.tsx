import type { ReactNode } from "react";

const BULLET = /^\s*(?:[-*\u2022\u00b7\u25cf\u25aa\u2013]|\d{1,2}[.)])\s+/;

/** A short line with no full stop, standing above more text, is a heading in a job post. */
function isHeading(line: string, before: string | undefined, after: string | undefined) {
  const text = line.trim();
  if (!after?.trim() || text.length > 60 || /[.!?,;]$/.test(text)) return false;
  if (text.endsWith(":")) return true;
  return !before?.trim() && /^[\p{Lu}\d]/u.test(text) && text.split(/\s+/).length <= 8;
}

/** A job post as it was meant to read: headings, lists and paragraphs, nothing rewritten. */
export function JobText({ text }: { text: string }) {
  const lines = text.replace(/\r/g, "").split("\n");
  const out: ReactNode[] = [];
  let list: string[] = [];
  const endList = (key: number) => {
    if (list.length)
      out.push(
        <ul key={`l${key}`}>
          {list.map((t, i) => (
            <li key={i}>{t}</li>
          ))}
        </ul>,
      );
    list = [];
  };
  lines.forEach((line, i) => {
    if (BULLET.test(line)) {
      list.push(line.replace(BULLET, "").trim());
      return;
    }
    if (!line.trim()) return; // a blank line between two bullets does not split the list
    endList(i);
    const next = lines.slice(i + 1).find((l) => l.trim());
    out.push(
      isHeading(line, lines[i - 1], next) ? (
        <h3 key={i}>{line.trim().replace(/:$/, "")}</h3>
      ) : (
        <p key={i}>{line.trim()}</p>
      ),
    );
  });
  endList(lines.length);
  return <div className="jp-post">{out}</div>;
}
