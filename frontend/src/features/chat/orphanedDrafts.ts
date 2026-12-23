/**
 * Drafts a closed window left under a new thread's own key. A window holds a Web Lock on each
 * key it has been on, so a free lock means nobody's. Plain http has no Web Locks away from
 * localhost, so nothing is taken there.
 */

import { loadDraft, storedDraftKeys } from "~/ui";
import { NEW_DRAFT } from "./threadDrafts";

/** The keys this window has been on. */
const held = new Set<string>();
/** The keys this window took over, none of them shown yet. */
const orphans = new Set<string>();

const lockName = (key: string): string => `heph.draft.${key}`;
const locks = (): LockManager | undefined =>
  "locks" in navigator ? navigator.locks : undefined;
const untilClosed = (): Promise<never> => new Promise(() => {});

/** Keep other windows off a new thread's own key for as long as this one is open. */
export function holdDraft(key: string): void {
  orphans.delete(key);
  if (held.has(key)) return;
  held.add(key);
  void locks()?.request(lockName(key), untilClosed);
}

/** Take over every stored key no open window holds. */
export function claimOrphans(): void {
  for (const key of storedDraftKeys(`${NEW_DRAFT}:`))
    void locks()?.request(lockName(key), { ifAvailable: true }, (lock) => {
      if (!lock || held.has(key)) return;
      orphans.add(key);
      return untilClosed();
    });
}

/** A key taken over that still has text, for the next new thread to open on. */
export function takeOrphan(): string | undefined {
  for (const key of orphans) {
    orphans.delete(key);
    if (loadDraft(key).trim()) return key;
  }
  return undefined;
}
