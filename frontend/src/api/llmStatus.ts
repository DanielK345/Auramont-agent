// Public LLM health endpoint (backend/routers/llm_status.py). Plain fetch on purpose: it must
// work for visitors with no token, and a 401-refresh retry from api/client.ts would be noise.

import { API_BASE_URL } from "./client";

export type LlmProviderName = "openai" | "gemini" | "deepseek";

export interface LlmProviderStatus {
  provider: LlmProviderName;
  model: string;
  state: "closed" | "open" | "half_open";
  available: boolean;
}

export interface LlmStatus {
  available: boolean;
  active: { provider: LlmProviderName; model: string } | null;
  providers: LlmProviderStatus[];
}

export async function fetchLlmStatus(signal?: AbortSignal): Promise<LlmStatus> {
  const response = await fetch(`${API_BASE_URL}/llm/status`, { signal });
  if (!response.ok) throw new Error(`LLM status request failed (${response.status})`);
  return (await response.json()) as LlmStatus;
}
