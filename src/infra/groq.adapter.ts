import { fetchWithTimeout, UpstreamError } from "./http";
import { logger } from "./logger";

export interface GroqConfig {
  apiKey: string;
  modelChain: string[];
  reasoningEffort: "low" | "medium" | "high";
}

export interface GroqResult {
  content: string;
  model: string;
  fallbackTriggered: boolean;
  promptTokens: number;
  completionTokens: number;
}

const URL = "https://api.groq.com/openai/v1/chat/completions";

/** Model-family specific parameters that keep reasoning text out of `content`. */
function reasoningParams(model: string, effort: string): Record<string, unknown> {
  if (model.startsWith("openai/gpt-oss")) return { reasoning_effort: effort, include_reasoning: false };
  if (model.startsWith("qwen/")) return { reasoning_effort: "none", reasoning_format: "hidden" };
  return {};
}

export class GroqAdapter {
  constructor(private cfg: GroqConfig) {}

  /** Tries each model in order; 429/503/5xx or an empty completion advances the chain. */
  async complete(system: string, user: string, signal?: AbortSignal): Promise<GroqResult> {
    let lastStatus: number | undefined;
    for (let i = 0; i < this.cfg.modelChain.length; i++) {
      const model = this.cfg.modelChain[i];
      let res: Response;
      try {
        res = await fetchWithTimeout(URL, {
          method: "POST",
          headers: { "Content-Type": "application/json", Authorization: `Bearer ${this.cfg.apiKey}` },
          body: JSON.stringify({
            model,
            temperature: 0.1,
            max_completion_tokens: 1200,
            messages: [
              { role: "system", content: system },
              { role: "user", content: user },
            ],
            ...reasoningParams(model, this.cfg.reasoningEffort),
          }),
          timeoutMs: 30_000,
          signal,
        });
      } catch (e) {
        if (signal?.aborted) throw new UpstreamError("groq", "request aborted");
        logger.warn({ model, err: e instanceof Error ? e.message : String(e) }, "groq.network_fallback");
        continue;
      }
      lastStatus = res.status;
      if (res.status === 429 || res.status >= 500) {
        logger.warn({ model, status: res.status }, "groq.rate_limited_fallback");
        continue;
      }
      if (!res.ok) throw new UpstreamError("groq", `HTTP ${res.status} ${(await res.text()).slice(0, 200)}`, res.status);

      const data = (await res.json()) as {
        choices?: { message?: { content?: string | null } }[];
        usage?: { prompt_tokens?: number; completion_tokens?: number };
      };
      const content = data.choices?.[0]?.message?.content?.trim() ?? "";
      if (!content) {
        logger.warn({ model }, "groq.empty_completion_fallback");
        continue;
      }
      return {
        content,
        model,
        fallbackTriggered: i > 0,
        promptTokens: data.usage?.prompt_tokens ?? 0,
        completionTokens: data.usage?.completion_tokens ?? 0,
      };
    }
    throw new UpstreamError("groq", "all models in the fallback chain failed", lastStatus ?? 429);
  }
}
