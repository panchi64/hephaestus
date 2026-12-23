import { choose, confirm } from "~/ui";
import { RewindRestoreBody } from "./components/RewindRestoreBody";
import type { TurnChanges } from "./data/putBack";
import type { RewindPreview } from "./data/rewind";
import { putBackRows } from "./putBack";
import { rewindRows, type RestoreChoice } from "./rewindRestore";
import { whileShown } from "./whileShown";

/** Put the file rewind to the operator in the shared confirmation dialog. */
export async function askRestore(
  conversationId: string,
  preview: RewindPreview,
  changed: boolean,
): Promise<RestoreChoice> {
  const choice = await choose({
    title: "Restore files first?",
    during: whileShown(conversationId),
    detail:
      "Turns from here on changed files in your folders. Restoring overwrites them with how they were before.",
    confirmLabel: "Restore files and continue",
    alternateLabel: "Continue without restoring",
    content: () => (
      <RewindRestoreBody
        rows={rewindRows(preview)}
        changed={changed}
        note="Covered: edits made with the file tools, a sub-agent's included. Not covered: files over 4 MiB and changes made by commands; Put back this turn covers those, one turn at a time."
      />
    ),
  });
  return choice === "confirm"
    ? "restore"
    : choice === "alternate"
      ? "skip"
      : "cancel";
}

/** Ask before putting one turn's changes back. */
export function askPutBack(
  conversationId: string,
  changes: TurnChanges,
): Promise<boolean> {
  return confirm({
    title: "Put back this turn?",
    during: whileShown(conversationId),
    detail:
      "Files go back to how they were before this turn, whatever changed them.",
    confirmLabel: "Put back",
    content: () => (
      <RewindRestoreBody
        rows={putBackRows(changes)}
        note="A file changed again since this turn is left as it is. Files over 4 MiB and regenerable folders such as node_modules are not kept."
      />
    ),
  });
}
