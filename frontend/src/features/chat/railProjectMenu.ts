/** What a project's heading in the thread list can do to the project. */

import { confirmThen, toast, type MenuItem } from "~/ui";
import {
  archiveProject,
  deleteProject,
  type Project,
} from "~/lib/stores/projects";
import {
  setStagedProjectId,
  stagedProjectId,
} from "~/lib/stores/stagedProject";
import { DELETE_PROJECT_DETAIL } from "~/features/projects/model";
import { couldnt } from "./couldnt";
import { closeThread, openThread, openThreadId, refreshSessions } from "./data";
import type { ChatSummary } from "./model";
import { onNewThread } from "./threadNavigation";

/** Hides the project and its threads; nothing is deleted. */
async function archive(
  project: Project,
  threads: readonly ChatSummary[],
): Promise<void> {
  const staged = stagedProjectId() === project.id;
  let restore: () => Promise<void>;
  try {
    restore = await archiveProject(project.id);
  } catch (err) {
    toast.error(couldnt(`archive ${project.name}`, err));
    return;
  }
  // Left open, an archived thread would have no row in the rail.
  const open = openThreadId();
  const closed =
    open && threads.find((s) => s.id === open)?.projectId === project.id
      ? open
      : null;
  if (closed) closeThread(closed);

  const undo = async (): Promise<void> => {
    try {
      await restore();
    } catch (err) {
      toast.error(couldnt(`bring back ${project.name}`, err));
      return;
    }
    // Only over the empty new thread the archive left behind, not where the operator has
    // gone since.
    if (!onNewThread()) return;
    if (closed) openThread(closed);
    else if (staged && stagedProjectId() === undefined)
      setStagedProjectId(project.id);
  };
  toast.success(`Archived ${project.name}`, {
    // It names the project, and a private thread it reopens asks for the PIN.
    action: { label: "Undo", onClick: () => void undo(), outlivesLock: true },
  });
}

/** Unlike archiving, deleting keeps the threads and unfiles them. */
function remove(project: Project): Promise<boolean> {
  return confirmThen({
    title: `Delete ${project.name}?`,
    detail: DELETE_PROJECT_DETAIL,
    confirmLabel: "Delete",
    tone: "alert",
    run: async () => {
      await deleteProject(project.id);
      refreshSessions();
    },
    success: `Deleted ${project.name}`,
    failure: (err) => couldnt(`delete ${project.name}`, err),
  });
}

/** `threads` is the list as the menu was drawn, to tell whether the open one goes with it. */
export function projectMenu(
  project: Project,
  threads: readonly ChatSummary[],
): MenuItem[] {
  return [
    {
      label: "Archive project",
      icon: "archive",
      onSelect: () => void archive(project, threads),
    },
    {
      label: "Delete project",
      icon: "trash",
      danger: true,
      onSelect: () => void remove(project),
    },
  ];
}
