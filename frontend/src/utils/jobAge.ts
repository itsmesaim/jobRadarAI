import type { Job } from "../types";

/** "Posted 12 days ago" or "Added 12 days ago": says which date the age counts from. */
export function ageLabel(job: Pick<Job, "age_days" | "age_basis">): string {
  if (job.age_days == null || !job.age_basis) return "";
  const verb = job.age_basis === "posted" ? "Posted" : "Added";
  if (job.age_days === 0) return `${verb} today`;
  return `${verb} ${job.age_days} ${job.age_days === 1 ? "day" : "days"} ago`;
}
