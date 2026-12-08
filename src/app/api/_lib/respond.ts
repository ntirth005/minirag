import { randomUUID } from "node:crypto";
import { NextResponse, type NextRequest } from "next/server";
import { ZodError } from "zod";
import type { TenantContext } from "@/domain/types";
import { getEnv } from "@/infra/env";
import { UpstreamError } from "@/infra/http";
import { logger } from "@/infra/logger";
import { mintSession, SESSION_COOKIE, verifySession } from "@/infra/security/session";
import { IngestError } from "@/services/ingestion.service";

export type ErrorCode =
  | "ERR_VALIDATION_FAILED"
  | "ERR_FORBIDDEN_ORIGIN"
  | "ERR_PAYLOAD_TOO_LARGE"
  | "ERR_RATE_LIMITED"
  | "ERR_UPSTREAM_PROVIDER"
  | "ERR_INTERNAL";

const STATUS: Record<ErrorCode, number> = {
  ERR_VALIDATION_FAILED: 400,
  ERR_FORBIDDEN_ORIGIN: 403,
  ERR_PAYLOAD_TOO_LARGE: 413,
  ERR_RATE_LIMITED: 429,
  ERR_UPSTREAM_PROVIDER: 502,
  ERR_INTERNAL: 500,
};

const HEADERS = { "Cache-Control": "no-store" };

export function errorResponse(code: ErrorCode, message: string, requestId: string, extra: { retry_after_sec?: number; details?: object } = {}) {
  const headers: Record<string, string> = { ...HEADERS, "X-Request-Id": requestId };
  if (extra.retry_after_sec) headers["Retry-After"] = String(extra.retry_after_sec);
  return NextResponse.json(
    { error: { code, message, details: extra.details ?? {}, ...(extra.retry_after_sec ? { retry_after_sec: extra.retry_after_sec } : {}), request_id: requestId } },
    { status: STATUS[code], headers },
  );
}

/** Maps any thrown error to the canonical envelope; stack traces are logged, never returned. */
export function handleError(e: unknown, requestId: string) {
  if (e instanceof ZodError) {
    return errorResponse("ERR_VALIDATION_FAILED", e.issues[0]?.message ?? "Invalid request.", requestId, { details: { issues: e.issues.map((i) => i.path.join(".")) } });
  }
  if (e instanceof IngestError) return errorResponse(e.code, e.message, requestId);
  if (e instanceof UpstreamError) {
    logger.error({ request_id: requestId, provider: e.provider, status: e.status, err: e.message }, "upstream.failed");
    if (e.provider === "groq" && e.status === 429) {
      return errorResponse("ERR_RATE_LIMITED", "The language models are busy. Please retry shortly.", requestId, { retry_after_sec: 15 });
    }
    return errorResponse("ERR_UPSTREAM_PROVIDER", "An upstream provider failed. Please retry.", requestId);
  }
  logger.error({ request_id: requestId, err: e instanceof Error ? e.stack : String(e) }, "request.failed");
  return errorResponse("ERR_INTERNAL", "Unexpected server error.", requestId);
}

export function newRequestId(): string {
  return randomUUID();
}

/** Rejects cross-origin mutations: Origin host must equal Host. */
export function sameOrigin(req: NextRequest): boolean {
  const origin = req.headers.get("origin");
  if (!origin) return true; // non-browser clients (curl, eval harness) send none
  try {
    return new URL(origin).host === req.headers.get("host");
  } catch {
    return false;
  }
}

export interface Resolved {
  tenant: TenantContext;
  /** Set only when a fresh session was minted; attach to the response. */
  newCookie?: string;
}

/** Verifies the signed session cookie or mints a new one. */
export function resolveTenant(req: NextRequest): Resolved {
  const env = getEnv();
  const existing = verifySession(req.cookies.get(SESSION_COOKIE)?.value, env.SESSION_SECRET, env.SESSION_TTL_SECONDS);
  if (existing) return { tenant: { tenantId: existing.sid, expiresAt: existing.iat + env.SESSION_TTL_SECONDS } };
  const { session, cookie } = mintSession(env.SESSION_SECRET);
  return { tenant: { tenantId: session.sid, expiresAt: session.iat + env.SESSION_TTL_SECONDS }, newCookie: cookie };
}

export function withSession<T extends NextResponse>(res: T, r: Resolved): T {
  const env = getEnv();
  res.headers.set("Cache-Control", "no-store");
  if (r.newCookie) {
    res.cookies.set(SESSION_COOKIE, r.newCookie, {
      httpOnly: true,
      sameSite: "lax",
      secure: process.env.NODE_ENV === "production",
      path: "/",
      maxAge: env.SESSION_TTL_SECONDS,
    });
  }
  return res;
}
