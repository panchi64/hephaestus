import { describe, expect, test } from "bun:test";
import {
  documentCount,
  INDEX_STATUS,
  rebuildingText,
  reindexedText,
  type RagSource,
} from "./model";

const source = (docCount: number): RagSource => ({
  id: `s${docCount}`,
  kind: "surface",
  label: "Memory",
  icon: "database",
  docCount,
  status: "indexed",
  lastIndexedAt: null,
  reindexable: true,
});

describe("toast text", () => {
  const threads = { kind: "surface", label: "Threads" } as const;

  test("a reindex reports what it embedded, or that there was nothing to", () => {
    expect(reindexedText(threads, 3)).toBe("Reindexed 3 passages in Threads");
    expect(reindexedText(threads, 0)).toBe("Nothing to reindex in Threads");
  });

  test("a queued folder re-crawl is never announced as done", () => {
    expect(reindexedText({ kind: "folder", label: "/notes" }, 0)).toBeNull();
  });

  test("a rebuild names the folders it set going", () => {
    expect(rebuildingText(1)).toBe("Rebuilding 1 folder");
    expect(rebuildingText(2)).toBe("Rebuilding 2 folders");
  });
});

describe("INDEX_STATUS", () => {
  test("a source with nothing in it never reads as indexed", () => {
    expect(INDEX_STATUS.empty).toEqual({ flag: "idle", label: "Empty" });
  });
});

describe("documentCount", () => {
  test("sums every source's documents", () => {
    expect(documentCount([source(4), source(2), source(1)])).toBe(7);
  });

  test("is zero with no sources", () => {
    expect(documentCount([])).toBe(0);
  });
});
