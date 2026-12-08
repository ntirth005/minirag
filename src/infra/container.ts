import { getEnv } from "./env";
import { GroqAdapter } from "./groq.adapter";
import { JinaAdapter } from "./jina.adapter";
import { QdrantAdapter } from "./qdrant.adapter";

export interface Container {
  qdrant: QdrantAdapter;
  jina: JinaAdapter;
  groq: GroqAdapter;
}

let instance: Container | undefined;

/** Composition root: real provider adapters, built once per server process. */
export function getContainer(): Container {
  if (instance) return instance;
  const env = getEnv();
  instance = {
    qdrant: new QdrantAdapter({ url: env.QDRANT_URL, apiKey: env.QDRANT_API_KEY, collection: env.QDRANT_COLLECTION }),
    jina: new JinaAdapter({ apiKey: env.JINA_API_KEY, embedModel: env.JINA_EMBED_MODEL, rerankModel: env.JINA_RERANK_MODEL }),
    groq: new GroqAdapter({ apiKey: env.GROQ_API_KEY, modelChain: env.GROQ_MODEL_CHAIN, reasoningEffort: env.GROQ_REASONING_EFFORT }),
  };
  return instance;
}
