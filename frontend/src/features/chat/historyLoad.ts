/**
 * Reading the open thread's history, and noticing when it has gone stale.
 *
 * Split from `mainChat.ts` because it answers a different question from the rest of the
 * controller: not "what is the room bound to" but "what does the backend say this thread
 * holds, and is that still true". `createHistoryLoad` is the read and what is withheld
 * from the stream while it is not the open thread's own; `watchLateRuns` is the pair of
 * effects that re-read it when a run starts somewhere this room cannot hear.
 */

import {
  createEffect,
  createMemo,
  createSignal,
  type Accessor,
} from "solid-js";
import { usePoll } from "~/lib/usePoll";
import { useChatSessionSettled } from "./data/conversations";
import { refreshSessions, useChatSessions } from "./data/sessions";
import { historyStatus, type HistoryStatus } from "./historyStatus";
import type { ChatSession } from "./model";

/** How often an open, idle thread looks at the list for a run started out of sight. */
const IDLE_LIST_POLL_MS = 20_000;

export interface HistoryLoad {
  /** The loaded history, but only when it is the open thread's own. The read keeps the
   *  previous thread's value across a source change, and feeding it to the stream would
   *  seed the wrong thread. So this is the one place the stream's inputs are withheld. */
  loaded: () => ChatSession | undefined;
  /** A `loaded` field, withheld in lockstep with it. */
  fromLoaded: <T>(pick: (s: ChatSession) => T) => () => T | undefined;
  /** Whether the open thread's history is loading, failed, or here. */
  history: Accessor<HistoryStatus>;
  /** Read the open thread's history again. */
  reloadHistory: () => void;
}

export function createHistoryLoad(
  currentId: Accessor<string | null>,
): HistoryLoad {
  // Bumped to re-read the open thread's history: the same source, so it takes a
  // revision to make the read ask again.
  const [reloads, setReloads] = createSignal(0);
  const session = useChatSessionSettled(currentId, reloads);
  const loaded = (): ChatSession | undefined => {
    const read = session.value();
    return read?.id === currentId() ? read : undefined;
  };
  const fromLoaded =
    <T>(pick: (s: ChatSession) => T) =>
    (): T | undefined => {
      const s = loaded();
      return s ? pick(s) : undefined;
    };
  // `failed` stays set until a later read succeeds, so it counts only for the thread
  // and attempt it landed on; a switch or a retry reads as loading.
  const [failedFor, setFailedFor] = createSignal<string | null>(null);
  // A same-thread reload keeps the status "ready", so this is what stops a second read
  // starting while one is in flight.
  let reloading = false;
  createEffect(
    () => ({
      landed: session.landed(),
      failed: session.failed(),
      id: currentId(),
    }),
    ({ landed, failed, id }, prev) => {
      if (prev && landed === prev.landed) return;
      reloading = false;
      setFailedFor(failed ? id : null);
    },
  );
  const history = createMemo(() =>
    historyStatus({
      id: currentId(),
      failed: failedFor() !== null && failedFor() === currentId(),
      holdsThisThread: loaded() !== undefined,
    }),
  );
  const reloadHistory = (): void => {
    if (reloading) return;
    reloading = true;
    setFailedFor(null);
    setReloads((n) => n + 1);
  };
  return { loaded, fromLoaded, history, reloadHistory };
}

/** Catch up when a sub-agent's report has woken the thread: the turn it opens has no event
 *  this room would hear, and a short one ends between two reads of the roster. Goes by the
 *  thread's newest run, skipping the ones this room drove itself. Call inside a reactive
 *  root. */
export function watchWokenRuns(w: {
  currentId: Accessor<string | null>;
  latestRunId: Accessor<string | null>;
  /** The run this room is streaming. */
  liveRunId: Accessor<string | null>;
  idle: Accessor<boolean>;
  catchUp: () => void;
}): void {
  let driven: string | null = null;
  let seen: { thread: string | null; runId: string } | null = null;
  createEffect(w.liveRunId, (runId) => {
    if (runId) driven = runId;
  });
  createEffect(
    () => ({
      thread: w.currentId(),
      runId: w.latestRunId(),
      idle: w.idle(),
    }),
    ({ thread, runId, idle }) => {
      if (!runId) return;
      // The first run named for a thread is the one its history was just read with.
      if (seen?.thread !== thread) seen = { thread, runId };
      if (runId === seen.runId || !idle) return;
      seen = { thread, runId };
      if (runId !== driven) w.catchUp();
    },
  );
}

/** What the late-run watch reads off the room and the stream. */
export interface LateRunWatch {
  currentId: Accessor<string | null>;
  history: Accessor<HistoryStatus>;
  reloadHistory: () => void;
  sending: Accessor<boolean>;
  activeRunId: Accessor<string | null>;
}

/** Find a run that started out of sight. Call inside a reactive root. */
export function watchLateRuns(w: LateRunWatch): void {
  // A run started somewhere this room is not watching — another tab, a scheduled
  // task — has no stream here to hear it on, and the history read
  // at open said the thread was idle. The rail already knows: each row's activity
  // edge is server-derived. So when a poll reports the open thread as busy while this
  // room is attached to nothing, read the thread again; its `active_run` is what the
  // stream's cold-read reattach keys on. It acts only on a new list, so one poll costs
  // at most one read — acting on a history status change too would make each read
  // trigger the next.
  const sessions = useChatSessions();
  createEffect(
    () => ({
      list: sessions(),
      id: w.currentId(),
      ready: w.history() === "ready",
      attached: w.sending() || w.activeRunId() !== null,
    }),
    ({ list, id, ready, attached }, prev) => {
      if (!prev || list === prev.list) return;
      if (!id || !list || !ready || attached) return;
      if (!list.find((s) => s.id === id)?.activity) return;
      w.reloadHistory();
    },
  );
  // The rail only polls while it already shows something running, so a run that
  // starts out of sight would never light its row for the poll above to act on. While
  // a thread is open and idle, look at the list now and then — slowly, and only while
  // the tab is on screen.
  usePoll(refreshSessions, IDLE_LIST_POLL_MS, {
    while: () => !!w.currentId() && w.history() === "ready" && !w.sending(),
    visibleOnly: true,
  });
}
