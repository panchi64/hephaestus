/**
 * Pointing the rail at a directory on the operator's machine.
 *
 * It lives on its own rather than inside whichever control happens to call it, so any
 * surface that offers a directory runs the same act and stages the same project.
 *
 * Any directory does. Projects are still the storage and the git machinery, but they are
 * not paperwork the operator files before they can start: the native chooser hands back
 * a host path, and the backend files it on first use, idempotently by the path itself.
 */

import { createSignal, type Accessor } from "solid-js";
import { toast } from "~/ui";
import { chooseFolder } from "~/lib/hostPicker";
import { pathLabel, plural } from "~/lib/format";
import { ensureProjectForPath, type Project } from "~/lib/stores/projects";
import { setStagedProjectId } from "~/lib/stores/stagedProject";
import { couldnt } from "./couldnt";
import { askFolderPath, offerTyping } from "./folderDialogs";

/** What to call a directory, wherever it is named.
 *
 *  The rail's heading and the chat header's subtitle must agree — they are two views of
 *  one staged thread, and a directory called one thing in the rail and another above the
 *  composer is exactly the ambiguity `parent/name` was added to remove. So the rule is
 *  written once: the operator's own name for the project when they have renamed it away
 *  from the directory's, and otherwise `parent/name`, which is the smallest thing that
 *  tells two directories both called `frontend` apart. */
export function directoryLabel(project: Project): string {
  const { parent, name } = pathLabel(project.rootPath);
  return project.name === name && parent ? `${parent}/${name}` : project.name;
}

export interface AddDirectory {
  /** Open the computer's folder window, file what comes back, and stage it as the project of
   *  the next thread. Resolves to null when the operator cancelled, the window couldn't open
   *  or the backend refused the path. */
  add: () => Promise<Project | null>;
  busy: Accessor<boolean>;
}

export function useAddDirectory(): AddDirectory {
  const [busy, setBusy] = createSignal(false);
  let asking = false;

  const from = async (
    ask: () => Promise<string | null>,
  ): Promise<Project | null> => {
    // Guarded here rather than by each caller disabling its own control: `busy` is
    // offered for the paint, but two choosers open from one double-click would both
    // resolve, and the second would overwrite the directory the operator picked first.
    if (asking) return null;
    asking = true;
    setBusy(true);
    try {
      const path = await ask();
      if (!path) return null;
      const project = await ensureProjectForPath(path);
      setStagedProjectId(project.id);
      // A worktree is cut from the project's base ref, so uncommitted work isn't in it.
      if ((project.repo.uncommittedChanges ?? 0) > 0)
        toast.info(
          `Talos won't see ${plural(project.repo.uncommittedChanges ?? 0, "uncommitted change")} in ${project.name} when it works in a worktree.`,
        );
      return project;
    } catch (err) {
      toast.error(couldnt("open that folder", err));
      return null;
    } finally {
      asking = false;
      setBusy(false);
    }
  };

  const add = (): Promise<Project | null> =>
    from(async () => {
      try {
        return await chooseFolder();
      } catch (err) {
        offerTyping(err, () => void from(askFolderPath));
        return null;
      }
    });

  return { add, busy };
}
