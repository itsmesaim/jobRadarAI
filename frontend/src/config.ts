// The one place the product name, contact address and domain live (frontend).
// Override per deploy with VITE_APP_NAME, VITE_CONTACT_EMAIL, VITE_APP_DOMAIN in frontend/.env.
// The backend reads APP_NAME and CONTACT_EMAIL from backend/.env.
export const APP_NAME = import.meta.env.VITE_APP_NAME || "Candour";
export const CONTACT_EMAIL = import.meta.env.VITE_CONTACT_EMAIL || "contact@saimjs.com";
export const APP_DOMAIN = import.meta.env.VITE_APP_DOMAIN || "candourai.saimjs.com";

// Logo wordmark: first word split at its second capital, e.g. "Candour" -> ["Job", "Radar"].
export function wordmarkParts(name: string = APP_NAME): [string, string] {
  const first = name.split(" ")[0];
  const m = first.match(/^(.+?)([A-Z].*)$/);
  return m ? [m[1], m[2]] : [first, ""];
}

// True only in the separate admin build (vite.admin.config.ts): no sign-up, no public pages.
export const IS_ADMIN_APP = import.meta.env.VITE_ADMIN_APP === "1";
