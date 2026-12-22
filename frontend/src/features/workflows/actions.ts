import { switchWithToast } from "~/features/library/actions";
import { updateWorkflow } from "./data";
import type { Workflow } from "./model";

/** Shows or hides a workflow in the composer's menu, with Undo. */
export function setWorkflowShownWithToast(
  workflow: Workflow,
  on: boolean,
): Promise<boolean> {
  return switchWithToast({
    run: (next) => updateWorkflow(workflow.id, { enabled: next }),
    on,
    failure: `Couldn't ${on ? "show" : "hide"} "/${workflow.name}"`,
    done: on
      ? `"/${workflow.name}" is shown in the menu.`
      : `"/${workflow.name}" is hidden from the menu.`,
  });
}
