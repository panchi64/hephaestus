/** Memory feature data contracts. Mirrors the backend `/memory/*` surface —
 *  single-operator long-term memory: content, description, pinned, timestamps, and
 *  whether an embedding exists. There is no "type"/category in the backend model. */

export interface Memory {
  id: string;
  content: string;
  /** The one-line index entry Talos sees for a pinned memory. The backend fills a
   *  blank one with the content's first line. */
  description: string;
  pinned: boolean;
  createdAt: string;
  updatedAt: string;
  /** True once a dense embedding has been computed (else keyword-only recall). */
  hasEmbedding: boolean;
}

/** A near-duplicate cluster from the dedup audit. The operator resolves it by
 *  deleting redundant members (the backend has no merge — audit only detects). */
export interface DuplicateGroup {
  memories: Memory[];
  similarity: number;
}

export interface DuplicateCheck {
  groups: DuplicateGroup[];
  /** Memories with no embedding, which the check can't compare. */
  unchecked: number;
}

/** The groups left once `deleted` ids are gone; one member on its own is no duplicate. */
export function remainingGroups(
  groups: DuplicateGroup[],
  deleted: ReadonlySet<string>,
): DuplicateGroup[] {
  return groups
    .map((g) => ({
      ...g,
      memories: g.memories.filter((m) => !deleted.has(m.id)),
    }))
    .filter((g) => g.memories.length > 1);
}

/** One hit from hybrid recall (`/memory/recall`). */
export interface RecallHit {
  id: string;
  content: string;
  /** How it matched: "semantic" | "keyword" | "both". */
  matchedBy: string;
  score: number;
}
