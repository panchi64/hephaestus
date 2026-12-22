/** Taking a queued message back: what was typed returns to the composer, with its files. */

import { flush } from "solid-js";
import { confirm, toast, type ComposerAttachment } from "~/ui";
import type { InboxItem } from "./inbox";
import { collectTyped } from "./queuedWithdrawals";

interface SentWith {
  files: ComposerAttachment[];
  /** Files named with `@`. Text that comes back to the room's composer carries them again
   *  by itself (`files/useFileRefs.ts`). */
  refs: string[];
}

/** What each queued message left with, for this page's life: the inbox doesn't say. */
const sentWith = new Map<string, SentWith>();

export function noteQueued(messageId: string, sent: SentWith): void {
  sentWith.set(messageId, sent);
}

export async function withdrawQueued(
  messageId: string,
  deps: {
    items: readonly InboxItem[];
    withdraw: (messageId: string) => Promise<boolean>;
    /** The composer the text goes back to can send files. */
    takesFiles: boolean;
    giveBack: (text: string, files: ComposerAttachment[]) => void;
  },
): Promise<void> {
  const item = deps.items.find((each) => each.id === messageId);
  if (!item) return;
  const sent = sentWith.get(messageId);
  // One that opens its own turn may carry files, which only the window it was sent from knows.
  const loses = sent
    ? !deps.takesFiles && sent.files.length + sent.refs.length > 0
    : item.turn;
  if (loses) {
    const ok = await confirm({
      title: "Withdraw this message?",
      detail: `Its text goes back to the composer. Any files attached to it or picked with @ do not${deps.takesFiles ? ", so add them again" : ", and this composer can't send files. Open the sub-agent as a thread to add them again"}.`,
      confirmLabel: "Withdraw",
    });
    if (!ok) return;
  }
  const { withdrawn, typed } = await collectTyped(messageId, async () => {
    const gone = await deps.withdraw(messageId);
    // Its row goes with it, and with the row any editor open on it.
    flush();
    return gone;
  });
  if (!withdrawn) {
    if (typed !== null) deps.giveBack(typed, []);
    return;
  }
  sentWith.delete(messageId);
  // A plugin posted it, so its own text isn't the operator's.
  if (item.sender !== null && typed === null)
    return void toast.info("Message withdrawn");
  deps.giveBack(typed ?? item.text, deps.takesFiles ? (sent?.files ?? []) : []);
  toast.info("Message withdrawn. It is back in the composer");
}
