/** Knowledge base (RAG) feature data contracts. */

import { plural } from "~/lib/format";
import type { IconName, Status } from "~/ui";

/** `empty`: nothing to search yet. */
export type RagIndexStatus =
  "indexed" | "empty" | "indexing" | "stale" | "error";

export const INDEX_STATUS: Record<
  RagIndexStatus,
  { flag: Status; label: string }
> = {
  indexed: { flag: "nominal", label: "Indexed" },
  empty: { flag: "idle", label: "Empty" },
  indexing: { flag: "info", label: "Indexing…" },
  stale: { flag: "warn", label: "Stale" },
  error: { flag: "alert", label: "Failed" },
};

/** Where a source's content originates.
 *  - `surface`: an in-app corpus surface (uploads, memory, threads) that is
 *    auto-indexed and managed where it lives. Not removable here — it's part of
 *    the system.
 *  - `folder`: an operator-added host path the server crawls and indexes.
 *    Removable. */
export type RagSourceKind = "surface" | "folder";

export interface RagSource {
  id: string;
  kind: RagSourceKind;
  /** Display name. For a `surface` it's the surface name ("Memory"); for a
   *  `folder` it's the host path. */
  label: string;
  /** Row icon — surfaces echo their nav icon; folders fall back to a path glyph. */
  icon: IconName;
  /** The app route that manages a surface, when it has one. */
  href?: string | null;
  /** The settings section that manages a surface, when that is where it lives. */
  settingsSection?: string | null;
  docCount: number;
  status: RagIndexStatus;
  /** Null for surfaces that report no timestamp and folders not yet indexed. */
  lastIndexedAt: string | null;
  /** Short reason for the last error, e.g. "Path not found". */
  errorHint?: string | null;
  /** False for a source a reindex would do nothing for. */
  reindexable: boolean;
}

/** What to say once a reindex request returns, or null for a folder, whose re-crawl has
 *  only been queued. */
export function reindexedText(
  source: Pick<RagSource, "kind" | "label">,
  embedded: number,
): string | null {
  if (source.kind === "folder") return null;
  return embedded > 0
    ? `Reindexed ${plural(embedded, "passage")} in ${source.label}`
    : `Nothing to reindex in ${source.label}`;
}

/** What "Rebuild index" set going: only the folders whose rebuild was accepted. */
export function rebuildingText(folders: number): string {
  return `Rebuilding ${plural(folders, "folder")}`;
}

export interface RagIndexStats {
  /** Null when no embedding endpoint is configured (recall is keyword-only). */
  embeddingModel: string | null;
  /** Null until the active embedding model has produced a vector. */
  dims: number | null;
  /** Stored chunks across the chunked sources, not documents: memory and records
   *  surfaces never enter the chunk store. */
  totalDocs: number;
  totalCollections: number;
}

/** Documents across every source, surfaces and folders alike. */
export function documentCount(sources: readonly RagSource[]): number {
  return sources.reduce((sum, source) => sum + source.docCount, 0);
}
