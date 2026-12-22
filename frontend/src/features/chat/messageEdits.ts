/**
 * Half-typed edits of messages already sent. They are kept with their thread's drafts, so
 * an edit is open again when the operator comes back to the thread, and a private one
 * stays off disk (`threadDrafts.ts`).
 */

import { loadDraft, saveDraft } from "~/ui";
import { threadEditsKey } from "./threadDrafts";

/** One message's edit, in the thread it was looked up in. */
export interface MessageEdit {
  /** What was typed over the message, or null when it isn't being edited. */
  text: string | null;
  /** Keep what is typed over it now; null drops it. */
  keep: (text: string | null) => void;
}

type Kept = Record<string, string>;

function read(key: string): Kept {
  try {
    const kept: unknown = JSON.parse(loadDraft(key) || "{}");
    return typeof kept === "object" && kept !== null ? (kept as Kept) : {};
  } catch {
    return {};
  }
}

export function messageEdit(
  conversationId: string,
  messageId: string,
): MessageEdit {
  const key = threadEditsKey(conversationId);
  return {
    text: read(key)[messageId] ?? null,
    keep: (text) => {
      const { [messageId]: _, ...others } = read(key);
      const kept = text === null ? others : { ...others, [messageId]: text };
      saveDraft(key, Object.keys(kept).length ? JSON.stringify(kept) : "");
    },
  };
}
