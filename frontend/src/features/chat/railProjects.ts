/** Which projects the thread list files under, and what their headings report. */

import type { Project, ProjectRepo } from "~/lib/stores/projects";

export interface ProjectScope {
  /** All projects, as opposed to one or none. */
  all: boolean;
  activeId: string | null;
  /** The project the next thread will be filed under. Its heading is where that thread will
   *  land, so it is listed whatever the scope. */
  stagedId?: string;
}

/** The projects in scope. With none chosen ("Unfiled only") that is no project at all. */
export function projectsInScope(
  projects: readonly Project[],
  { all, activeId, stagedId }: ProjectScope,
): Project[] {
  return projects.filter(({ id }) => all || id === activeId || id === stagedId);
}

/** What a heading says about its folder. Nothing for a clean git repository. */
export type FolderStatus =
  | { kind: "missing" }
  | { kind: "not-a-repo" }
  | { kind: "uncommitted"; changes: number };

export function folderStatus(repo: ProjectRepo): FolderStatus | undefined {
  if (!repo.exists) return { kind: "missing" };
  if (!repo.isGitRepo) return { kind: "not-a-repo" };
  return repo.uncommittedChanges
    ? { kind: "uncommitted", changes: repo.uncommittedChanges }
    : undefined;
}
