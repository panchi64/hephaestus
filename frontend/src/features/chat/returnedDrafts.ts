/**
 * Where a refused message goes: back to the draft of the thread it was sent from, which may
 * not be the one on screen any more. A new thread that has been left can be reached by Back
 * alone, so what its own draft holds goes on to the one new threads share.
 */

import { loadDraft, saveDraft, type ComposerAttachment } from "~/ui";
import { sharedDraft, type NewThreadVisit } from "./newThreadVisit";
import { holdDraft } from "./orphanedDrafts";

export interface OpenComposer {
  /** The draft key on screen, or null while the composer is not. */
  key: () => string | null;
  receive: (text: string, files: ComposerAttachment[]) => void;
}

/** The composers on screen: the room's and a sub-agent's. */
const open = new Set<OpenComposer>();
/** Drafts persist text only, so returned files wait here, for this page's life. */
const files = new Map<string, ComposerAttachment[]>();

/** The shared key for each new thread's own key, once that thread has been left. */
const left = new Map<string, string>();
/** What a left thread's own key last gave to the shared draft. */
const given = new Map<string, { text: string; files: ComposerAttachment[] }>();
let waiting: () => readonly { draft: string }[] = () => [];

/** Called by whatever draws a composer, while it is mounted; returns the release. */
export function provideComposer(composer: OpenComposer): () => void {
  open.add(composer);
  return () => void open.delete(composer);
}

/** Called once by the controller, with the new threads whose first message is still out. */
export function provideWaiting(visits: typeof waiting): void {
  waiting = visits;
}

export function returnDraft(
  key: string,
  text: string,
  returned: ComposerAttachment[] = [],
): void {
  // The newest, since one being replaced can still be on its way out.
  const here = [...open].findLast((composer) => composer.key() === key);
  if (here) return here.receive(text, returned);
  saveDraft(key, above(text, loadDraft(key)));
  keepReturnedFiles(key, returned);
}

/** Keep a refused message's files with the draft its text is under. */
export function keepReturnedFiles(
  key: string,
  returned: ComposerAttachment[],
): void {
  if (returned.length) files.set(key, [...(files.get(key) ?? []), ...returned]);
  if (left.has(key)) gatherLeft();
}

const above = (text: string, written: string): string =>
  text && written ? `${text}\n${written}` : text || written;

/** The files waiting for a thread's composer, which has them from here on. */
export function takeReturnedFiles(key: string): ComposerAttachment[] {
  const held = files.get(key) ?? [];
  files.delete(key);
  return held;
}

/** Move what left threads hold to the shared draft. One that waits for its answer keeps its
 *  text, which goes with it if the message is accepted, and so does the shared draft. */
export function gatherLeft(): void {
  for (const [key, shared] of left) {
    if (waiting().some((w) => w.draft === key || w.draft === shared)) continue;
    const text = loadDraft(key);
    const returned = takeReturnedFiles(key);
    if (!text.trim() && !returned.length) continue;
    saveDraft(key, "");
    // Its text and its files can come in turn.
    const before = given.get(key);
    given.set(key, {
      text: above(text, before?.text ?? ""),
      files: [...(before?.files ?? []), ...returned],
    });
    returnDraft(shared, text, returned);
  }
}

/** The operator has left this new thread. */
export function leaveVisit(visit: NewThreadVisit): void {
  const shared = sharedDraft(visit.private);
  if (visit.draft === shared) return;
  left.set(visit.draft, shared);
  gatherLeft();
}

/** The operator is on this new thread, perhaps again. What it gave up is still there if
 *  nobody has touched or sent it since. */
export function enterVisit(visit: NewThreadVisit): void {
  left.delete(visit.draft);
  const gave = given.get(visit.draft);
  given.delete(visit.draft);
  const shared = sharedDraft(visit.private);
  if (visit.draft !== shared) holdDraft(visit.draft);
  if (!gave || loadDraft(shared) !== gave.text) return;
  const ids = (list: ComposerAttachment[] = []) =>
    list.map((file) => file.id).join();
  if (ids(files.get(shared)) !== ids(gave.files)) return;
  saveDraft(shared, "");
  takeReturnedFiles(shared);
  returnDraft(visit.draft, gave.text, gave.files);
}
