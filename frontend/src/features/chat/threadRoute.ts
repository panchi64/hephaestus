/**
 * What a URL under `/chat` shows, decided from the location, the thread list and the
 * Private area's lock. `useThreadRoute.ts` acts on the answers.
 */

import type { HistoryStatus } from "./historyStatus";

const ROOT = "/chat";
const NEW = "new";

export type ThreadPlace =
  | { at: "elsewhere" }
  /** Bare `/chat`, which stands for the most recent thread. */
  | { at: "entry" }
  | { at: "new" }
  | { at: "thread"; id: string };

export function threadPath(id: string | null): string {
  return `${ROOT}/${id === null ? NEW : encodeURIComponent(id)}`;
}

function decoded(segment: string): string {
  try {
    return decodeURIComponent(segment);
  } catch {
    return segment;
  }
}

export function placeOf(pathname: string): ThreadPlace {
  const [, root, segment, ...rest] = pathname.replace(/\/+$/, "").split("/");
  if (`/${root}` !== ROOT || rest.length > 0) return { at: "elsewhere" };
  if (!segment) return { at: "entry" };
  if (segment === NEW) return { at: "new" };
  return { at: "thread", id: decoded(segment) };
}

export interface ThreadSituation {
  place: ThreadPlace;
  /** Newest first; undefined until the first read lands. */
  sessions: readonly { id: string }[] | undefined;
  sessionsFailed: boolean;
  /** The thread a first turn has just created, while the URL still says `/chat/new`. */
  adopted: string | null;
  /** The thread known to be filed in the Private area. */
  privateId: string | null;
  /** The Private area is known to be shut. */
  privateLocked: boolean;
  /** The thread the room is seated on, and how its history read stands. */
  seat: string | null;
  history: HistoryStatus;
}

export type ThreadView =
  | { kind: "elsewhere" }
  /** `to` is the path to move on to, null while the list is still loading. */
  | { kind: "entry"; to: string | null }
  | { kind: "new" }
  | { kind: "thread"; id: string }
  | { kind: "locked"; id: string }
  | { kind: "missing"; id: string };

export function resolveThread(s: ThreadSituation): ThreadView {
  switch (s.place.at) {
    case "elsewhere":
      return { kind: "elsewhere" };
    case "entry":
      if (s.sessions)
        return { kind: "entry", to: threadPath(s.sessions[0]?.id ?? null) };
      return { kind: "entry", to: s.sessionsFailed ? threadPath(null) : null };
    case "new":
      return s.adopted === null
        ? { kind: "new" }
        : { kind: "thread", id: s.adopted };
    case "thread": {
      const { id } = s.place;
      const read = s.seat === id ? s.history : "loading";
      if (read === "locked" || (s.privateLocked && s.privateId === id))
        return { kind: "locked", id };
      return { kind: read === "missing" ? "missing" : "thread", id };
    }
  }
}

export const sameView = (a: ThreadView, b: ThreadView): boolean =>
  a.kind === b.kind &&
  ("id" in a ? a.id : null) === ("id" in b ? b.id : null) &&
  ("to" in a ? a.to : null) === ("to" in b ? b.to : null);

/** The thread the room belongs on, or undefined to leave it: a run keeps streaming while
 *  the operator is on another page. A shut private thread is always put down. */
export function seatFor(
  view: ThreadView,
  s: Pick<ThreadSituation, "seat" | "privateId" | "privateLocked">,
): string | null | undefined {
  switch (view.kind) {
    case "new":
    case "locked":
      return null;
    case "thread":
    case "missing":
      return view.id;
    default:
      return s.privateLocked && s.seat !== null && s.seat === s.privateId
        ? null
        : undefined;
  }
}

/** The path that should take this one's place in history, if any. */
export function redirectFor(
  place: ThreadPlace,
  view: ThreadView,
): string | null {
  if (view.kind === "entry") return view.to;
  if (place.at === "new" && view.kind === "thread") return threadPath(view.id);
  return null;
}

/** What the tab calls the view; null where the page's own name serves. */
export function viewTitle(
  view: ThreadView,
  openTitle: string | undefined,
): string | null {
  switch (view.kind) {
    case "new":
      return "New thread";
    case "locked":
      return "Private thread";
    case "missing":
      return "Thread not found";
    case "thread":
      return openTitle ?? null;
    default:
      return null;
  }
}
