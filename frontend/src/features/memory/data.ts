import { query, revalidate } from "@solidjs/router";
import { createMemo, type Accessor } from "solid-js";
import { api } from "~/lib/api";
import type { DuplicateCheck, Memory, RecallHit } from "./model";

/* ── Backend DTOs → seam types ────────────────────────────────────────────── */

interface MemoryOut {
  id: string;
  content: string;
  description: string;
  pinned: boolean;
  created_at: string;
  updated_at: string;
  has_embedding: boolean;
}

interface DuplicateGroupOut {
  memory_ids: string[];
  similarity: number;
}

interface RecallHitOut {
  id: string;
  content: string;
  matched_by: string;
  score: number;
}

function toMemory(dto: MemoryOut): Memory {
  return {
    id: dto.id,
    content: dto.content,
    description: dto.description,
    pinned: dto.pinned,
    createdAt: dto.created_at,
    updatedAt: dto.updated_at,
    hasEmbedding: dto.has_embedding,
  };
}

/* ── List (the seam) ──────────────────────────────────────────────────────── */

async function fetchMemories(): Promise<Memory[]> {
  const rows = await api.get<MemoryOut[]>("/memory");
  return rows.map(toMemory);
}

const getMemories = query(fetchMemories, "memories");

export function useMemories(): Accessor<Memory[]> {
  return createMemo(() => getMemories());
}

/** Invalidate the list after a mutation. */
export function refreshMemories(): void {
  revalidate(getMemories.key);
}

/* ── Mutations ────────────────────────────────────────────────────────────── */

export async function addMemory(draft: {
  content: string;
  description: string;
  pinned: boolean;
}): Promise<void> {
  await api.post("/memory", draft);
  refreshMemories();
}

export async function updateMemory(
  id: string,
  patch: { content?: string; description?: string; pinned?: boolean },
): Promise<void> {
  await api.patch(`/memory/${id}`, patch);
  refreshMemories();
}

export async function deleteMemory(id: string): Promise<void> {
  await api.del(`/memory/${id}`);
  refreshMemories();
}

/* ── Recall + audit (on demand) ───────────────────────────────────────────── */

export async function recall(query: string, limit = 5): Promise<RecallHit[]> {
  const hits = await api.post<RecallHitOut[]>("/memory/recall", {
    query,
    limit,
  });
  return hits.map((h) => ({
    id: h.id,
    content: h.content,
    matchedBy: h.matched_by,
    score: h.score,
  }));
}

/** Run the duplicate check and resolve each group's member ids to full memories. Rejects
 *  when either read fails, so a failure never looks like a clean result. */
export async function auditDuplicates(): Promise<DuplicateCheck> {
  const groups = await api.post<DuplicateGroupOut[]>("/memory/audit");
  // Read after the audit, which syncs memory files into the store first.
  const memories = await fetchMemories();
  const byId = new Map(memories.map((m) => [m.id, m]));
  return {
    groups: groups.map((g) => ({
      similarity: g.similarity,
      memories: g.memory_ids
        .map((id) => byId.get(id))
        .filter((m): m is Memory => m !== undefined),
    })),
    unchecked: memories.filter((m) => !m.hasEmbedding).length,
  };
}
