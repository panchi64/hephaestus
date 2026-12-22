/**
 * Where unsent text for each thread is kept. A private thread's stays in memory: storage can
 * be read without the PIN or the operator's password.
 */

import { keepDraftsInMemory, setDraftHome, type DraftHome } from "~/ui";

/** The draft new ordinary threads share, and the one new private threads do. */
export const NEW_DRAFT = "chat:new";
export const NEW_PRIVATE_DRAFT = "chat:new:private";

keepDraftsInMemory(NEW_PRIVATE_DRAFT);

/** The key the room's composer keeps a saved thread's unsent draft under. */
export const threadDraftKey = (id: string): string => `chat:${id}`;

/** The key a thread's half-typed edits of sent messages are kept under
 *  (`messageEdits.ts`). */
export const threadEditsKey = (id: string): string => `edits:${id}`;

/** The key `SubagentDetail` keeps the draft of a message to a sub-agent under. */
export const agentDraftKey = (id: string): string => `agent:${id}`;

/** Whether a thread is in the Private area, or `unknown` until something has said. */
export type Filing = "private" | "ordinary" | "unknown";

const HOMES: Record<Filing, DraftHome> = {
  private: "memory",
  ordinary: "storage",
  unknown: "undecided",
};

/** Keep a thread's drafts where its filing allows: its own, its message edits, and the one
 *  written to it from its parent's panel. */
export function fileDrafts(id: string, filing: Filing): void {
  setDraftHome(threadDraftKey(id), HOMES[filing]);
  setDraftHome(threadEditsKey(id), HOMES[filing]);
  setDraftHome(agentDraftKey(id), HOMES[filing]);
}
