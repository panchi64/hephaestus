/** What a project's heading in the thread list can do to the project. */

import { confirmThen, toast, type MenuItem } from "~/ui";
import {
  deleteProject,
  updateProject,
  type Project,
} from "~/lib/stores/projects";
import {
  setStagedProjectId,
  stagedProjectId,
} from "~/lib/stores/stagedProject";
import { DELETE_PROJECT_DETAIL } from "~/features/projects/model";
import { couldnt } from "./couldnt";
import { closeThread, openThreadId, refreshSessions } from "./data";
import type { ChatSummary } from "./model";

function unstage(projectId: string): void {
  if (stagedProjectId() === projectId) setStagedProjectId(undefined);
}

/** Hides the project and its threads; nothing is deleted. */
async function archive(
  project: Project,
  threads: readonly ChatSummary[],
): Promise<void> {
  try {
    await updateProject(project.id, { archived: true });
  } catch (err) {
    toast.error(couldnt(`archive ${project.name}`, err));
    return;
  }
  unstage(project.id);
  // Left open, an archived thread would have no row in the rail.
  const open = openThreadId();
  if (open && threads.find((s) => s.id === open)?.projectId === project.id)
    closeThread(open);
  toast.success(`Archived ${project.name}`, {
    action: {
      label: "Undo",
      onClick: () =>
        void updateProject(project.id, { archived: false }).catch(
          (err: unknown) =>
            toast.error(couldnt(`bring back ${project.name}`, err)),
        ),
    },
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
      unstage(project.id);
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
