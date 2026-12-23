/**
 * The composer's queued-message edit (`composerRecall.ts`), with its text returned to the
 * thread it was opened in whenever the edit ends without the operator ending it.
 */

import { onCleanup } from "solid-js";
import type { ComposerRecallApi } from "~/ui";
import {
  createComposerRecall,
  type ComposerRecallDeps,
} from "./composerRecall";
import { handToWithdrawal } from "./queuedWithdrawals";
import { returnDraft } from "./returnedDrafts";

export interface ReturningRecall {
  api: ComposerRecallApi;
  /** End an open edit because its composer is going away. */
  leave: () => void;
}

export function createReturningRecall(
  deps: Omit<ComposerRecallDeps, "stash"> & {
    /** The open thread's draft key. */
    draftKey: () => string;
  },
): ReturningRecall {
  // Plain, since the message, the inbox and the open thread can all be gone by the time
  // the text has to go back.
  let edit: {
    messageId: string | undefined;
    key: string;
    from: string;
    typed: string;
  } | null = null;
  const giveBack = (): void => {
    const left = edit;
    edit = null;
    const typed = left?.typed.trim();
    if (!left || !typed || typed === left.from.trim()) return;
    if (!handToWithdrawal(left.messageId, typed)) returnDraft(left.key, typed);
  };

  const recall = createComposerRecall({ ...deps, stash: giveBack });
  // A microtask later the room has let go of its composer, which can take no more text.
  onCleanup(() => queueMicrotask(giveBack));

  return {
    api: {
      ...recall,
      step: (direction) => {
        const moved = recall.step(direction);
        // It only ever moves off an edit with nothing changed in it.
        if (moved) edit = null;
        return moved;
      },
      write: (text) => {
        edit ??= {
          messageId: recall.target() ?? undefined,
          key: deps.draftKey(),
          from: recall.draft() ?? "",
          typed: "",
        };
        edit.typed = text;
        recall.write(text);
      },
      save: () => {
        edit = null;
        recall.save();
      },
      cancel: () => {
        edit = null;
        recall.cancel();
      },
    },
    leave: () => {
      recall.cancel();
      giveBack();
    },
  };
}
