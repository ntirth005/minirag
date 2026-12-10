# Original design specification

These six documents are the design written before the build. They were written for TypeScript, Next.js, Groq and Pino. The shipped system is Python 3.12 and FastAPI on Vercel, with DeepSeek and an OpenRouter chain as the LLM, so file names such as `src/*.ts` map to `app/` in Python.

They are kept to show how the design evolved. For what is actually built, read the numbered documents one level up (the file names repeat, the folder tells them apart) and the [roadmap](../07-roadmap.md).

| Spec | As-built document |
| :-- | :-- |
| 01 system architecture | [01](../01-system-architecture.md) |
| 02 chunking and retrieval spec | [02](../02-chunking-and-retrieval.md) |
| 03 API contract | [03](../03-api-contract.md) |
| 04 security and isolation | [04](../04-security-and-isolation.md) |
| 05 observability and benchmarking | [05](../05-observability.md) |
| 06 frontend, eval and deployment | [06](../06-evaluation-and-deployment.md) |
