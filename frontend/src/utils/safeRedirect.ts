// Where to go after login. `next` comes from the URL, so anyone can craft it:
// only same-origin paths are allowed (no open redirect to another site).
const BASE = "http://jobradar.invalid";

export function safeNextPath(next: string | null | undefined): string {
  if (!next || !next.startsWith("/")) return "/";
  try {
    // The URL parser resolves tricks like "//evil.com", "/\evil.com" and
    // tab/newline-split hosts the same way a browser would.
    const url = new URL(next, BASE);
    if (url.origin !== BASE || url.pathname === "/login") return "/";
    return url.pathname + url.search + url.hash;
  } catch {
    return "/";
  }
}

export function loginUrlFor(loc: { pathname: string; search: string; hash: string }): string {
  const here = loc.pathname + loc.search + loc.hash;
  return here === "/" ? "/login" : `/login?next=${encodeURIComponent(here)}`;
}
