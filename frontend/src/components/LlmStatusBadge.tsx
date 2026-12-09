import { useEffect, useState } from "react";
import { fetchLlmStatus, type LlmStatus } from "../api/llmStatus";

// Breaker state changes when a request fails, not on a timer, so a modest poll is enough.
const POLL_MS = 15000;

type Health = { kind: "loading" } | { kind: "unreachable" } | { kind: "ok"; status: LlmStatus };

const PROVIDER_LABEL: Record<string, string> = { openai: "OpenAI", gemini: "Gemini", deepseek: "DeepSeek" };

const STATE_LABEL: Record<string, string> = {
  closed: "hoạt động",
  half_open: "đang thử lại",
  open: "tạm ngưng",
};

function describe(health: Health): { tone: "ok" | "down" | "pending"; label: string; title: string } {
  if (health.kind === "loading") return { tone: "pending", label: "AI…", title: "Đang kiểm tra trạng thái AI" };
  if (health.kind === "unreachable") {
    return { tone: "down", label: "Mất kết nối", title: "Không kết nối được tới máy chủ để kiểm tra AI" };
  }

  const { status } = health;
  const details = status.providers
    .map((p) => `${PROVIDER_LABEL[p.provider] ?? p.provider} (${p.model}): ${STATE_LABEL[p.state] ?? p.state}`)
    .join("\n");

  if (status.available && status.active) {
    return { tone: "ok", label: status.active.model, title: `AI đang hoạt động\n${details}` };
  }
  return {
    tone: "down",
    label: "AI ngừng hoạt động",
    title: status.providers.length ? `Không có mô hình AI nào hoạt động\n${details}` : "Chưa cấu hình khóa API cho mô hình AI nào",
  };
}

/** Small light + model name for the LLM chain: green while any provider can answer, red when none can. */
export function LlmStatusBadge() {
  const [health, setHealth] = useState<Health>({ kind: "loading" });

  useEffect(() => {
    let controller: AbortController | null = null;

    const refresh = () => {
      controller?.abort();
      controller = new AbortController();
      const current = controller;
      fetchLlmStatus(current.signal)
        .then((status) => setHealth({ kind: "ok", status }))
        .catch(() => {
          if (!current.signal.aborted) setHealth({ kind: "unreachable" });
        });
    };

    const tick = () => {
      if (document.visibilityState === "visible") refresh();
    };

    refresh();
    const timer = window.setInterval(tick, POLL_MS);
    document.addEventListener("visibilitychange", tick);
    return () => {
      controller?.abort();
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
    };
  }, []);

  const { tone, label, title } = describe(health);

  return (
    <div className={`llm-status llm-status--${tone}`} role="status" aria-live="polite" title={title}>
      <span className="llm-status-dot" aria-hidden="true" />
      <span className="llm-status-label">{label}</span>
    </div>
  );
}
