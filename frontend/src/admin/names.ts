const NAMES: Record<string, string> = {
  openai: "OpenAI",
  mistral: "Mistral",
  deepseek: "DeepSeek",
  xai: "xAI",
  anthropic: "Anthropic",
  ollama: "Ollama",
};
export const providerName = (p: string) => NAMES[p?.toLowerCase()] || p;
