import { jobsApi } from "../api";
import { askConfirm } from "../components/askConfirm";

// Before building a CV: does the listing still look live? Only a clear
// "closed" asks the user; "unknown" or a failed check never blocks a build.
export async function confirmListingOpen(jobId: string): Promise<boolean> {
  try {
    const { status } = await jobsApi.listingStatus(jobId);
    if (status !== "closed") return true;
  } catch {
    return true;
  }
  return askConfirm({
    title: "This job may be closed",
    body: "The job page looks closed or removed. Make a CV and cover letter for it anyway?",
    yes: "Make it anyway",
  });
}
