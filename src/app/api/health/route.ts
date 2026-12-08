import { NextResponse } from "next/server";
import { getEnv } from "@/infra/env";
import { getContainer } from "@/infra/container";

export const runtime = "nodejs";

export async function GET() {
  const reachable = await getContainer().qdrant.health();
  return NextResponse.json(
    { status: reachable ? "ok" : "degraded", qdrant: { reachable, collection: getEnv().QDRANT_COLLECTION }, timestamp: new Date().toISOString() },
    { status: reachable ? 200 : 503, headers: { "Cache-Control": "no-store" } },
  );
}
