import { getErrorDetail, type ApiError } from "../api/client";

/** What to tell the user when a PDF download fails. Never blames the pack for a server error. */
export function downloadMessage(kind: "CV" | "Cover letter", err: unknown): string {
  const status = (err as ApiError | undefined)?.response?.status;
  if (status === 404 || status === 409) return "Build the apply pack first";
  return getErrorDetail(err) || `${kind} download failed. Try again.`;
}
