/** Taking a queued message back: what was typed returns to the composer, with its files. */

import { confirm, toast, type ComposerAttachment } from "~/ui";
import type { InboxItem } from "./inbox";

/** The files each queued message left with, for this page's life: the inbox doesn't say. */
const filesOf = new Map<string, ComposerAttachment[]>();

export function noteQueued(
  messageId: string,
  files: ComposerAttachment[],
): void {
  filesOf.set(messageId, files);
}

export async function withdrawQueued(
  messageId: string,
  deps: {
    items: readonly InboxItem[];
    withdraw: (messageId: string) => Promise<InboxItem | null>;
    giveBack: (text: string, files: ComposerAttachment[]) => void;
  },
): Promise<void> {
  const files = filesOf.get(messageId);
  // One that opens its own turn may carry files, which only the window it was sent from knows.
  if (!files && deps.items.find((item) => item.id === messageId)?.turn) {
    const ok = await confirm({
      title: "Withdraw this message?",
      detail:
        "Its text goes back to the composer. Any files attached to it do not, so attach them again.",
      confirmLabel: "Withdraw",
    });
    if (!ok) return;
  }
  const item = await deps.withdraw(messageId);
  if (!item) return;
  filesOf.delete(messageId);
  // A plugin posted it, so the text isn't the operator's.
  if (item.sender !== null) return void toast.info("Message withdrawn");
  deps.giveBack(item.text, files ?? []);
  toast.info("Message withdrawn. It is back in the composer");
}
