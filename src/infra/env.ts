import { z } from "zod";

const schema = z.object({
  QDRANT_URL: z.string().url(),
  QDRANT_API_KEY: z.string().min(1),
  QDRANT_COLLECTION: z.string().min(1).default("minirag_chunks_v1"),
  JINA_API_KEY: z.string().min(1),
  JINA_EMBED_MODEL: z.string().min(1).default("jina-embeddings-v5-text-small"),
  JINA_RERANK_MODEL: z.string().min(1).default("jina-reranker-v3.5"),
  LLM_BASE_URL: z.string().url().default("https://api.groq.com/openai/v1"),
  LLM_API_KEY: z.string().min(1),
  LLM_MODEL_CHAIN: z
    .string()
    .default("openai/gpt-oss-20b,openai/gpt-oss-120b,qwen/qwen3.8-27b")
    .transform((s) => s.split(",").map((m) => m.trim()).filter(Boolean)),
  LLM_REASONING_EFFORT: z.enum(["low", "medium", "high"]).default("low"),
  SESSION_SECRET: z.string().min(32),
  CRON_SECRET: z.string().min(16),
  SESSION_TTL_SECONDS: z.coerce.number().int().positive().default(3600),
  RERANK_MIN_SCORE: z.coerce.number().min(0).max(1).default(0.25),
  RERANK_KEEP_SCORE: z.coerce.number().min(0).max(1).default(0.2),
  RERANK_WARN_SCORE: z.coerce.number().min(0).max(1).default(0.5),
});

export type Env = z.infer<typeof schema>;

let cached: Env | undefined;

/** Validates server env once, on first use; throws a readable error listing every bad variable. */
export function getEnv(): Env {
  if (cached) return cached;
  const parsed = schema.safeParse(process.env);
  if (!parsed.success) {
    const issues = parsed.error.issues.map((i) => `${i.path.join(".")}: ${i.message}`).join("; ");
    throw new Error(`Invalid environment: ${issues}`);
  }
  cached = parsed.data;
  return cached;
}
