/**
 * One visit to `/chat/new`: what the thread it starts will be filed under, and where its
 * unsent text is kept. It rides in the browser's history entry, because every new thread
 * has the same URL and only the entry tells two of them apart, on Back and after a reload.
 */

import { NEW_DRAFT, NEW_PRIVATE_DRAFT } from "./threadDrafts";

export interface NewThreadVisit {
  /** Null for an entry no surface here made, such as a typed URL. */
  visit: string | null;
  projectId?: string;
  private: boolean;
  /** The key its composer keeps the draft under. */
  draft: string;
}

export const BARE_VISIT: NewThreadVisit = {
  visit: null,
  private: false,
  draft: NEW_DRAFT,
};

let made = 0;

/** The draft new threads share, so text left unsent is there the next time. */
export const sharedDraft = (filedPrivate: boolean): string =>
  filedPrivate ? NEW_PRIVATE_DRAFT : NEW_DRAFT;

/** A thread takes the shared draft, or keeps its own while an earlier one still waits for
 *  its answer (`waiting`), or when it opens with a message of its own (`ownDraft`): a
 *  refused message returns to the key it left from, and must not meet a different thread
 *  there. What its own holds when it is left moves on (`returnedDrafts.ts`). `draft` opens it
 *  on a key a closed window left behind (`orphanedDrafts.ts`). */
export function makeVisit(options: {
  projectId?: string;
  private?: boolean;
  draft?: string;
  ownDraft?: boolean;
  waiting?: readonly { draft: string }[];
}): NewThreadVisit {
  // Not `randomUUID`, which plain-http origins lack.
  const visit = `${Date.now().toString(36)}-${++made}`;
  const shared = sharedDraft(options.private ?? false);
  const taken =
    options.ownDraft || options.waiting?.some((w) => w.draft === shared);
  return {
    visit,
    projectId: options.projectId,
    private: options.private ?? false,
    draft: options.draft ?? (taken ? `${shared}:${visit}` : shared),
  };
}

/** The visit a history entry's state holds, or null when it holds none. */
export function visitOf(state: unknown): NewThreadVisit | null {
  if (typeof state !== "object" || state === null) return null;
  if (!("visit" in state && "private" in state && "draft" in state))
    return null;
  const { visit, private: filedPrivate, draft } = state;
  if (visit !== null && typeof visit !== "string") return null;
  if (typeof filedPrivate !== "boolean" || typeof draft !== "string")
    return null;
  const projectId = "projectId" in state ? state.projectId : undefined;
  return {
    visit,
    private: filedPrivate,
    draft,
    projectId: typeof projectId === "string" ? projectId : undefined,
  };
}

export const sameVisit = (
  a: NewThreadVisit | null,
  b: NewThreadVisit | null,
): boolean =>
  a === b ||
  (a !== null &&
    b !== null &&
    a.visit === b.visit &&
    a.projectId === b.projectId &&
    a.private === b.private &&
    a.draft === b.draft);
