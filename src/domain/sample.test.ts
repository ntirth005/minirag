import { readFileSync } from "node:fs";
import { describe, expect, it } from "vitest";
import { chunkDocument } from "./chunking/chunker";

describe("bundled sample corpus", () => {
  const chunks = chunkDocument(readFileSync("src/data/sample-corpus.md", "utf8"), { title: "Helios" });
  it("indexes into section-bounded chunks containing every gold-set fact", () => {
    const all = chunks.map((c) => c.displayText).join("\n");
    for (const phrase of ["RF = 3", "W = 2", "1.8 ms", "LRU-K (K=2)", "LFU-TinyLFU", "VIRTUAL_NODES_PER_SERVER = 150", "FNV-1a", "500 ms", "rebalanceRange"]) {
      expect(all).toContain(phrase);
    }
  });
});
