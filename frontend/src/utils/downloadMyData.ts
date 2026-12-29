import toast from "react-hot-toast";
import { userApi } from "../api/index";

/** Saves everything the server holds about the user as one JSON file. */
export async function downloadMyData() {
  try {
    const data = await userApi.exportData();
    const url = URL.createObjectURL(
      new Blob([JSON.stringify(data, null, 2)], { type: "application/json" }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = `jobradar-data-${new Date().toISOString().slice(0, 10)}.json`;
    a.click();
    URL.revokeObjectURL(url);
    toast.success("Data downloaded");
  } catch {
    toast.error("Export failed");
  }
}
