const NAMES: Record<string, string> = {
  openai: "OpenAI",
  mistral: "Mistral",
  deepseek: "DeepSeek",
  xai: "xAI",
  anthropic: "Anthropic",
  ollama: "Ollama",
};
export const providerName = (p: string) => NAMES[p?.toLowerCase()] || p;

export const SOURCE: Record<string, string> = {
  jooble: "Jooble",
  indeed: "Indeed",
  jsearch: "JSearch",
  ats: "Career boards",
};
export const PROBLEM: Record<string, string> = {
  quota: "out of quota",
  rate_limit: "rate limited",
  auth: "key rejected",
  network: "not responding",
  missing_key: "not connected yet, add its API key on the server",
};
// Older and newer code name the same job differently: one label for both.
const JOB: Record<string, string> = {
  chat: "Job chat",
  job_chat: "Job chat",
  cv_upload: "CV reading",
  cv_parsing: "CV reading",
  apply_pack: "CV and cover letter",
  rating: "Job rating",
};
export const jobName = (operation: string) => JOB[operation] || operation;
export const when = (iso?: string) =>
  iso ? new Date(iso).toLocaleString([], { dateStyle: "medium", timeStyle: "short" }) : "never";
export const errText = (e: any) =>
  typeof e?.response?.data?.detail === "string" ? e.response.data.detail : "Something went wrong";
