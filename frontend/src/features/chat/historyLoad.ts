/**
 * Reading the open thread's history, and re-reading it when a run starts somewhere this
 * room cannot hear.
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
  /** Only the open thread's history: the read keeps the previous thread's value across a
   *  source change, which would seed the stream with the wrong thread. */
  loaded: () => ChatSession | undefined;
  /** A `loaded` field, withheld in lockstep with it. */
  fromLoaded: <T>(pick: (s: ChatSession) => T) => () => T | undefined;
  history: Accessor<HistoryStatus>;
  reloadHistory: () => void;
}

export function createHistoryLoad(
  currentId: Accessor<string | null>,
): HistoryLoad {
  // A revision bump makes the read ask again for the same source.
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
  // A same-thread reload stays "ready", so this blocks a second concurrent read.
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

/** Catch up on turns a sub-agent report opens, which this room hears no event for. Keys on
 *  the newest run, skipping runs this room drove. Call inside a reactive root. */
export function watchWokenRuns(w: {
  currentId: Accessor<string | null>;
  /** Undefined until read; null for a thread with no run the backend still knows of. */
  latestRunId: Accessor<string | null | undefined>;
  /** The run this room is streaming. */
  liveRunId: Accessor<string | null>;
  idle: Accessor<boolean>;
  catchUp: () => void;
}): void {
  let driven: string | null = null;
  let seen: { thread: string | null; runId: string | null } | null = null;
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
      if (runId === undefined) return;
      // The first answer for a thread, a run or none, is what its history was read with.
      if (seen?.thread !== thread) seen = { thread, runId };
      if (runId === seen.runId || !idle) return;
      seen = { thread, runId };
      if (runId !== null && runId !== driven) w.catchUp();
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
  // A run started elsewhere shows in the list's server-derived activity; a re-read gives the
  // reattach its `active_run`. Acts only on a new list, or each read would trigger the next.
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
  // The rail polls only while something shows running, so poll slowly here to notice.
  usePoll(refreshSessions, IDLE_LIST_POLL_MS, {
    while: () => !!w.currentId() && w.history() === "ready" && !w.sending(),
    visibleOnly: true,
  });
}
