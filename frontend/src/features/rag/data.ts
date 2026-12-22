import { query, revalidate } from "@solidjs/router";
import { createMemo, type Accessor } from "solid-js";
import { api } from "~/lib/api";
import type { RagIndexStats, RagSource } from "./model";

// The /corpus out-shapes are camelCase and match the model one-for-one.
const getRagSources = query(
  () => api.get<RagSource[]>("/corpus/sources"),
  "corpus-sources",
);
const getIndexStats = query(
  () => api.get<RagIndexStats>("/corpus/stats"),
  "corpus-stats",
);

export function refreshCorpus(): void {
  revalidate([getRagSources.key, getIndexStats.key]);
}

export function useRagSources(): Accessor<RagSource[]> {
  return createMemo(() => getRagSources());
}

export function useIndexStats(): Accessor<RagIndexStats> {
  return createMemo(() => getIndexStats());
}

/** Register a host folder as a corpus source; indexing starts server-side. */
export async function addRagSource(path: string): Promise<void> {
  await api.post("/corpus/folders", { path });
  refreshCorpus();
}

/** Remove an operator-added folder source and its indexed chunks. */
export async function removeRagSource(id: string): Promise<void> {
  await api.del(`/corpus/folders/${id}`);
  refreshCorpus();
}

/** Reindex one source — heal a surface's embeddings, or re-crawl a folder. */
export async function reindexSource(id: string): Promise<number> {
  const { embedded } = await api.post<{ embedded: number }>(
    `/corpus/sources/${id}/reindex`,
  );
  refreshCorpus();
  return embedded;
}

/** Re-crawl one folder source from scratch. */
export async function rebuildSource(id: string): Promise<void> {
  await api.post(`/corpus/sources/${id}/rebuild`);
  refreshCorpus();
}

/** Re-crawl every operator-added folder (the global "rebuild index" action).
 *  Surfaces own their own content, so only folders are rebuilt here. */
export async function rebuildAllFolders(
  sources: RagSource[],
): Promise<{ rebuilding: number; errors: unknown[] }> {
  const folders = sources.filter((s) => s.kind === "folder");
  const results = await Promise.allSettled(
    folders.map((s) => api.post(`/corpus/sources/${s.id}/rebuild`)),
  );
  refreshCorpus();
  const errors = results.flatMap((r) =>
    r.status === "rejected" ? [r.reason as unknown] : [],
  );
  return { rebuilding: folders.length - errors.length, errors };
}
