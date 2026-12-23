import { confirm } from "./components/confirmState";

export const askDiscard = (): Promise<boolean> =>
  confirm({
    title: "Discard your changes?",
    detail: "What you changed here hasn't been saved.",
    confirmLabel: "Discard",
    cancelLabel: "Keep editing",
    tone: "alert",
  });

/**
 * Runs `action` at once when nothing is unsaved, and otherwise only after the operator
 * agrees to discard. For a dialog's own Cancel button, beside its `dirty` prop.
 *
 * @param dirty Whether there are unsaved edits.
 * @param action What leaves them behind, such as closing the dialog.
 */
export async function discardThen(
  dirty: boolean,
  action: () => void,
): Promise<void> {
  if (dirty && !(await askDiscard())) return;
  action();
}
