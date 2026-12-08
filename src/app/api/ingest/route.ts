import { NextResponse, type NextRequest } from "next/server";
import { z } from "zod";
import { getContainer } from "@/infra/container";
import { IngestionService } from "@/services/ingestion.service";
import { errorResponse, handleError, newRequestId, resolveTenant, sameOrigin, withSession } from "../_lib/respond";

export const maxDuration = 60;
export const runtime = "nodejs";

const IngestJsonSchema = z.object({
  title: z.string().trim().min(1).max(160).optional(),
  source: z.string().trim().min(1).max(160).default("pasted-text"),
  text: z.string().min(20, "Input must contain at least 20 characters").max(50_000, "Input exceeds 50,000 characters"),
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
    const input = IngestJsonSchema.parse(body);
    const resolved = resolveTenant(req);
    const result = await new IngestionService(getContainer()).ingest(resolved.tenant, input, AbortSignal.timeout(40_000));
    return withSession(NextResponse.json(result, { status: 201, headers: { "X-Request-Id": requestId } }), resolved);
  } catch (e) {
    return handleError(e, requestId);
  }
}
