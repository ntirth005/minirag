import { NextResponse, type NextRequest } from "next/server";
import { z } from "zod";
import { getEnv } from "@/infra/env";
import { getContainer } from "@/infra/container";
import { QueryService } from "@/services/query.service";
import { errorResponse, handleError, newRequestId, resolveTenant, sameOrigin, withSession } from "../_lib/respond";

export const maxDuration = 60;
export const runtime = "nodejs";

const QueryRequestSchema = z.object({
  query: z.string().trim().min(3, "Question must be at least 3 characters").max(1_000, "Question must be at most 1,000 characters"),
  top_k: z.number().int().min(1).max(5).default(5),
  doc_ids: z.array(z.string().regex(/^[a-f0-9]{24}$/)).max(5).optional(),
});

export async function POST(req: NextRequest) {
  const requestId = newRequestId();
  if (!sameOrigin(req)) return errorResponse("ERR_FORBIDDEN_ORIGIN", "Cross-origin requests are not allowed.", requestId);
  try {
    let body: unknown;
    try {
      body = await req.json();
    } catch {
      return errorResponse("ERR_VALIDATION_FAILED", "Request body must be valid JSON.", requestId);
    }
    const input = QueryRequestSchema.parse(body);
    const env = getEnv();
    const resolved = resolveTenant(req);
    const svc = new QueryService(getContainer(), {
      minScore: env.RERANK_MIN_SCORE,
      keepScore: env.RERANK_KEEP_SCORE,
      warnScore: env.RERANK_WARN_SCORE,
    });
    const result = await svc.query(resolved.tenant, { query: input.query, topK: input.top_k, docIds: input.doc_ids }, AbortSignal.timeout(40_000));
    return withSession(NextResponse.json(result, { headers: { "X-Request-Id": requestId } }), resolved);
  } catch (e) {
    return handleError(e, requestId);
  }
}
