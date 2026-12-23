/** The operator's actions on a skill, the same from its row and from its page. */

import { failureText } from "~/features/library/model";
import { switchWithToast } from "~/features/library/actions";
import { refreshRevisions } from "~/features/revisions/data";
import { confirmThen, toast } from "~/ui";
import {
  deleteSkill,
  exportSkill,
  setSkillPinned,
  setSkillPublished,
} from "./data";
import type { SkillSummary } from "./model";

/** `undoable` is for a menu action; the page's own toggle is its own undo. */
export function setSkillPublishedWithToast(
  skill: SkillSummary,
  on: boolean,
  undoable: boolean,
): Promise<boolean> {
  return switchWithToast({
    run: async (next) => {
      await setSkillPublished(skill.id, next);
      refreshRevisions();
    },
    on,
    failure: `Couldn't ${on ? "publish" : "unpublish"} "${skill.name}"`,
    done: undoable
      ? on
        ? `"${skill.name}" published. Talos and your agents can see it.`
        : `"${skill.name}" unpublished, back to draft.`
      : undefined,
  });
}

export function setSkillPinnedWithToast(
  skill: SkillSummary,
  on: boolean,
  undoable: boolean,
): Promise<boolean> {
  return switchWithToast({
    run: (next) => setSkillPinned(skill.id, next),
    on,
    failure: `Couldn't ${on ? "pin" : "unpin"} "${skill.name}"`,
    done: undoable
      ? on
        ? `"${skill.name}" pinned. It is named in every thread.`
        : `"${skill.name}" unpinned. It is found by search only.`
      : undefined,
  });
}

/** Resolves true when the skill was deleted. */
export function deleteSkillWithConfirm(skill: SkillSummary): Promise<boolean> {
  return confirmThen({
    title: `Delete "${skill.name}"?`,
    detail:
      "The skill and every file in its bundle are permanently removed. Export it first if you want a copy.",
    confirmLabel: "Delete",
    tone: "alert",
    run: () => deleteSkill(skill.id),
    success: `Deleted "${skill.name}"`,
    failure: (err) => failureText(`Couldn't delete "${skill.name}"`, err),
  });
}

export async function exportSkillWithToast(skill: SkillSummary): Promise<void> {
  try {
    await exportSkill(skill.id, skill.name);
  } catch (err) {
    toast.error(failureText(`Couldn't export "${skill.name}"`, err));
  }
}
