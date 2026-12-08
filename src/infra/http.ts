/** fetch with a hard timeout; the caller's signal (e.g. request deadline) is honoured too. */
export async function fetchWithTimeout(
  url: string,
  init: RequestInit & { timeoutMs: number },
): Promise<Response> {
  const { timeoutMs, signal, ...rest } = init;
  const timeout = AbortSignal.timeout(timeoutMs);
  return fetch(url, { ...rest, signal: signal ? AbortSignal.any([signal, timeout]) : timeout });
}

export class UpstreamError extends Error {
  constructor(
    public provider: "qdrant" | "jina" | "groq",
    message: string,
    public status?: number,
  ) {
    super(`${provider}: ${message}`);
  }
}
