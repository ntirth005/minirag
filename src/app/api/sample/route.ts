import { readFile } from "node:fs/promises";
import path from "node:path";
import { NextResponse } from "next/server";
import { titleFrom } from "@/services/ingestion.service";

export const runtime = "nodejs";

export const SUGGESTED_QUERIES = [
  "What replication factor and write quorum does Helios use for cross-AZ durability?",
  "What is the p99 write latency and eviction policy for Tier-1 vs. Tier-2 nodes?",
  "How many virtual nodes per physical server are assigned in ConsistentHashRing, and which hash function is used?",
  "How do the failure-detector heartbeat interval and ring rebalancing interact during a node outage?",
  "What is the monthly enterprise pricing per terabyte for Helios Managed Cloud?",
];

export async function GET() {
  const content = await readFile(path.join(process.cwd(), "src/data/sample-corpus.md"), "utf8");
  return NextResponse.json(
    {
      title: titleFrom(content, "Sample"),
      source: "helios-cache-spec.md",
      content,
      char_count: content.length,
      suggested_queries: SUGGESTED_QUERIES,
    },
    { headers: { "Cache-Control": "public, max-age=3600" } },
  );
}
