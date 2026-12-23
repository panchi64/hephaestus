/**
 * Where unsent text for each thread is kept. A private thread's stays in memory: storage can
 * be read without the PIN or the operator's password.
 */

import {
  keepDraftsInMemory,
  setDraftHome,
  storedDraftKeys,
  type DraftHome,
} from "~/ui";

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

/** Every key a thread has text under: its own draft, its message edits, and the one written
 *  to it from its parent's panel. */
const KEYS = [threadDraftKey, threadEditsKey, agentDraftKey];

/** Keep a thread's drafts where its filing allows. */
export function fileDrafts(id: string, filing: Filing): void {
  for (const key of KEYS) setDraftHome(key(id), HOMES[filing]);
}

/** Drop a deleted thread's drafts, and anything still written under its keys. */
export function dropDrafts(id: string): void {
  for (const key of KEYS) setDraftHome(key(id), "nowhere");
}

/** The threads with text in localStorage. */
export function threadsWithDrafts(): string[] {
  const ids = KEYS.flatMap((key) => {
    const prefix = key("");
    return storedDraftKeys(prefix).map((stored) => stored.slice(prefix.length));
  });
  // A new thread's draft is under `chat:` too, with no thread behind it yet.
  const fresh = NEW_DRAFT.slice(threadDraftKey("").length);
  return [...new Set(ids)].filter(
    (id) => id !== fresh && !id.startsWith(`${fresh}:`),
  );
}
