import { query, revalidate } from "@solidjs/router";
import { createMemo, type Accessor } from "solid-js";
import { api } from "~/lib/api";
import { createSettled, type Settled } from "~/lib/settled";

/* ── Backend DTOs → seam types ────────────────────────────────────────────── */

export type ChangeStatus = "added" | "removed" | "changed";

export interface Revision {
  number: number;
  note: string;
  sizeBytes: number;
  createdAt: string;
}

export interface FileChange {
  path: string;
  status: ChangeStatus;
  /** Unified diff; null for a binary file. */
  patch: string | null;
}

export interface RevisionOut {
  number: number;
  note: string;
  size_bytes: number;
  created_at: string;
}

export interface FileChangeOut {
  path: string;
  status: ChangeStatus;
  patch: string | null;
}

export function toRevision(dto: RevisionOut): Revision {
  return {
    number: dto.number,
    note: dto.note,
    sizeBytes: dto.size_bytes,
    createdAt: dto.created_at,
  };
}

export function toFileChange(dto: FileChangeOut): FileChange {
  return { path: dto.path, status: dto.status, patch: dto.patch };
}

/** Added and removed line counts of a unified diff's hunks. */
export function patchStats(patch: string): { added: number; removed: number } {
  let added = 0;
  let removed = 0;
  let inHunk = false;
  for (const line of patch.split("\n")) {
    if (line.startsWith("@@")) inHunk = true;
    else if (!inHunk) continue;
    else if (line.startsWith("+")) added++;
    else if (line.startsWith("-")) removed++;
  }
  return { added, removed };
}

/** What the restore confirmation says, naming the typed edits it would drop. */
export function restoreDetail(unsaved: boolean): string {
  const base =
    "The current contents are replaced with this version. A published item records the restore as a new version.";
  return unsaved ? `${base} Your unsaved changes are discarded.` : base;
}

/* ── Requests ─────────────────────────────────────────────────────────────── */

/** `kind` is the collection the item lives in; `id` is the item's id. */
export function revisionsBase(
  kind: "skills" | "agents" | "plugins",
  id: string,
): string {
  return `/${kind}/${encodeURIComponent(id)}/revisions`;
}

export async function listRevisions(base: string): Promise<Revision[]> {
  return (await api.get<RevisionOut[]>(base)).map(toRevision);
}

/** How the item now differs from its latest published version. */
export async function getUnpublishedChanges(
  base: string,
): Promise<FileChange[]> {
  return (await api.get<FileChangeOut[]>(`${base}/changes`)).map(toFileChange);
}

/** How the item now differs from version `n`; empty when identical. */
export async function getRevisionDiff(
  base: string,
  n: number,
): Promise<FileChange[]> {
  return (await api.get<FileChangeOut[]>(`${base}/${n}`)).map(toFileChange);
}

const getRevisions = query(listRevisions, "revisions:list");
const getPendingChanges = query(getUnpublishedChanges, "revisions:changes");
const getDiff = query(getRevisionDiff, "revisions:diff");

export function useRevisions(base: Accessor<string>): Accessor<Revision[]> {
  return createMemo(() => getRevisions(base()));
}

export function usePendingChanges(
  base: Accessor<string>,
): Accessor<FileChange[]> {
  return createMemo(() => getPendingChanges(base()));
}

/** The pending changes for a view that must not wait on them; never waits. */
export function usePendingChangesSettled(
  base: Accessor<string>,
): Settled<FileChange[]> {
  return createSettled(usePendingChanges(base));
}

/** `undefined` while no version is selected. */
export function useRevisionDiff(
  base: Accessor<string>,
  n: Accessor<number | null>,
): Accessor<FileChange[] | undefined> {
  return createMemo(() => {
    const selected = n();
    return selected === null ? undefined : getDiff(base(), selected);
  });
}

/** Re-reads the history, pending changes and diffs; call after anything that may change them. */
export function refreshRevisions(): void {
  revalidate([getRevisions.key, getPendingChanges.key, getDiff.key]);
}

export async function restoreRevision(base: string, n: number): Promise<void> {
  await api.post<void>(`${base}/${n}/restore`);
  refreshRevisions();
}
