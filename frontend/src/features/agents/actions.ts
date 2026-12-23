/** The operator's actions on an agent, the same from its row and from its page. */

import { failureText } from "~/features/library/model";
import { switchWithToast } from "~/features/library/actions";
import { refreshRevisions } from "~/features/revisions/data";
import { confirmThen, toast } from "~/ui";
import { deleteAgent, exportAgent, setAgentPublished } from "./data";
import type { Agent } from "./model";

/** `undoable` is for a menu action; the page's own toggle is its own undo. */
export function setAgentPublishedWithToast(
  agent: Agent,
  on: boolean,
  undoable: boolean,
): Promise<boolean> {
  return switchWithToast({
    run: async (next) => {
      await setAgentPublished(agent.id, next);
      refreshRevisions();
    },
    on,
    failure: `Couldn't ${on ? "publish" : "unpublish"} "${agent.name}"`,
    done: undoable
      ? on
        ? `"${agent.name}" published. Threads can run as it.`
        : `"${agent.name}" unpublished, back to draft.`
      : undefined,
  });
}

/** Resolves true when the agent was deleted. */
export function deleteAgentWithConfirm(agent: Agent): Promise<boolean> {
  return confirmThen({
    title: `Delete "${agent.name}"?`,
    detail:
      "The agent is permanently removed. Threads already running as it keep their record, but can no longer be sent to it. Export it first if you want a copy.",
    confirmLabel: "Delete",
    tone: "alert",
    run: () => deleteAgent(agent.id),
    success: `Deleted "${agent.name}"`,
    failure: (err) => failureText(`Couldn't delete "${agent.name}"`, err),
  });
}

export async function exportAgentWithToast(agent: Agent): Promise<void> {
  try {
    await exportAgent(agent.id, agent.name);
  } catch (err) {
    toast.error(failureText(`Couldn't export "${agent.name}"`, err));
  }
}
