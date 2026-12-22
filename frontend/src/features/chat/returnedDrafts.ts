/**
 * Where a refused message goes: back to the draft of the thread it was sent from, which may
 * not be the one on screen any more.
 */

import { loadDraft, saveDraft, type ComposerAttachment } from "~/ui";

export interface OpenComposer {
  /** The draft key on screen, or null while the composer is not. */
  key: () => string | null;
  receive: (text: string, files: ComposerAttachment[]) => void;
}

let open: OpenComposer | null = null;
/** Drafts persist text only, so returned files wait here, for this page's life. */
const files = new Map<string, ComposerAttachment[]>();

/** Called by the room while it is mounted; returns the release. */
export function provideComposer(composer: OpenComposer): () => void {
  open = composer;
  return () => {
    if (open === composer) open = null;
  };
}

export function returnDraft(
  key: string,
  text: string,
  returned: ComposerAttachment[] = [],
): void {
  if (open?.key() === key) return open.receive(text, returned);
  const written = loadDraft(key);
  saveDraft(key, written ? `${text}\n${written}` : text);
  if (returned.length) files.set(key, [...(files.get(key) ?? []), ...returned]);
}

/** The files waiting for a thread's composer, which has them from here on. */
export function takeReturnedFiles(key: string): ComposerAttachment[] {
  const waiting = files.get(key) ?? [];
  files.delete(key);
  return waiting;
}
