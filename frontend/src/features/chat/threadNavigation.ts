/**
 * How any surface opens a thread or starts one: by changing the URL, which the room then
 * follows (`useThreadRoute.ts`). Plain functions, so a store or a request can call them too.
 */

import { parkFirstMessage, type FirstMessage } from "./data/entry";
import { mainChat } from "./mainChat";
import { makeVisit, type NewThreadVisit } from "./newThreadVisit";
import { takeOrphan } from "./orphanedDrafts";
import { placeOf, threadPath } from "./threadRoute";

export interface ThreadNavigator {
  pathname: () => string;
  /** What the current history entry holds; see `newThreadVisit.ts`. */
  state: () => unknown;
  /** `replace` takes the current entry's place and keeps its query, which is where an open
   *  settings dialog lives. */
  go: (
    path: string,
    options?: { replace?: boolean; state?: NewThreadVisit },
  ) => void;
}

export interface NewThreadOptions {
  /** The project to file it under; none when left out. */
  projectId?: string;
  /** File it in the Private area. */
  private?: boolean;
  /** Sent as soon as the room is on the new thread. */
  message?: FirstMessage;
}

let navigator: ThreadNavigator | null = null;

/** Called by the thread route while the app shell is up; returns the release. */
export function provideThreadNavigator(next: ThreadNavigator): () => void {
  navigator = next;
  return () => {
    if (navigator === next) navigator = null;
  };
}

/** Show a thread. Picking the one already open reads its history again, which is how a
 *  failed load recovers, or asks again whether the lock really hides it. */
export function openThread(id: string): void {
  const chat = mainChat();
  parkFirstMessage(null);
  if (chat.currentId() === id) chat.reselect();
  else if (chat.isShut(id)) void chat.checkFiling();
  navigator?.go(threadPath(id));
}

/** Start a new thread. One still waiting for its first message is that new thread already,
 *  and only takes the project, unless it would change sides of the Private area: what was
 *  typed for a private thread must not reach an ordinary one. Text a closed window left
 *  behind opens in a thread of its own. */
export function newThread(options: NewThreadOptions = {}): void {
  const chat = mainChat();
  parkFirstMessage(options.message ?? null);
  const onNew = placeOf(navigator?.pathname() ?? "").at === "new";
  const here = chat.visit();
  const untouched =
    onNew &&
    chat.currentId() === null &&
    !chat.waiting().some((w) => w.visit === here.visit);
  const orphan = options.message || options.private ? undefined : takeOrphan();
  if (!orphan && untouched && here.private === (options.private ?? false)) {
    navigator?.go(threadPath(null), {
      replace: true,
      state: { ...here, projectId: options.projectId },
    });
    return;
  }
  navigator?.go(threadPath(null), {
    state: makeVisit({
      projectId: options.projectId,
      private: options.private,
      draft: orphan,
      ownDraft: options.message !== undefined && !options.message.unsent,
      waiting: chat.waiting(),
    }),
  });
}

/** The thread the URL names, or the one the room holds while the operator is elsewhere. */
export function openThreadId(): string | null {
  const place = placeOf(navigator?.pathname() ?? "");
  return place.at === "thread" ? place.id : mainChat().currentId();
}

/** Whether the page is a new thread with nothing sent in it. */
export const onNewThread = (): boolean =>
  placeOf(navigator?.pathname() ?? "").at === "new" &&
  mainChat().currentId() === null;

/** A thread was deleted or put away: leave it for a new one if it is the open one. From
 *  another page this only empties the room. */
export function closeThread(id: string): void {
  if (openThreadId() !== id) return;
  const chat = mainChat();
  const state = makeVisit({ waiting: chat.waiting() });
  const place = placeOf(navigator?.pathname() ?? "");
  if (place.at === "thread")
    navigator?.go(threadPath(null), { replace: true, state });
  else chat.seat(null, state);
}
