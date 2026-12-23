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
import { errorText } from "~/ui";
import { useChatSession } from "./data/conversations";
import { refreshSessions, useChatSessions } from "./data/sessions";
import {
  historyFailure,
  historyStatus,
  type HistoryFailure,
  type HistoryStatus,
} from "./historyStatus";
import type { ChatSession } from "./model";

export interface HistoryLoad {
  /** Only the open thread's history: the read keeps the previous thread's value across a
   *  source change, which would seed the stream with the wrong thread. */
  loaded: () => ChatSession | undefined;
  /** A `loaded` field, withheld in lockstep with it. */
  fromLoaded: <T>(pick: (s: ChatSession) => T) => () => T | undefined;
  history: Accessor<HistoryStatus>;
  /** Why the latest read of the open thread failed, or undefined. */
  historyError: Accessor<string | undefined>;
  reloadHistory: () => void;
}

/** `unread` names a thread whose transcript is still being written by its first run here,
 *  which has nothing to read until that run ends. */
export function createHistoryLoad(
  currentId: Accessor<string | null>,
  unread: Accessor<string | null>,
): HistoryLoad {
  // A revision bump makes the read ask again for the same source.
  const [reloads, setReloads] = createSignal(0);
  const source = createMemo(() => {
    const id = currentId();
    return id === unread() ? null : id;
  });
  const read = useChatSession(source, reloads);
  const [held, setHeld] = createSignal<ChatSession | undefined>();
  // How the latest attempt ended; a fresh object each time, so a repeat failure counts.
  const [ended, setEnded] = createSignal<{
    why: HistoryFailure | null;
    reason?: string;
  }>({ why: null });
  // Tagged with its thread, so a switch reads as loading.
  const [failure, setFailure] = createSignal<{
    id: string | null;
    why: HistoryFailure;
    reason?: string;
  } | null>(null);
  // A same-thread reload stays "ready", so this blocks a second concurrent read.
  let reloading = false;
  createEffect(read, {
    effect: (session) => {
      setEnded({ why: null });
      setHeld(() => session);
    },
    error: (err) => {
      setEnded({ why: historyFailure(err), reason: errorText(err) });
    },
  });
  createEffect(
    () => ({ last: ended(), id: source() }),
    ({ last, id }, prev) => {
      if (last === prev?.last) return;
      reloading = false;
      setFailure(
        last.why === null ? null : { id, why: last.why, reason: last.reason },
      );
    },
  );
  const loaded = (): ChatSession | undefined => {
    const session = held();
    return session?.id === currentId() ? session : undefined;
  };
  const fromLoaded =
    <T>(pick: (s: ChatSession) => T) =>
    (): T | undefined => {
      const s = loaded();
      return s ? pick(s) : undefined;
    };
  const failed = () => {
    const last = failure();
    return last?.id === source() ? last : null;
  };
  const history = createMemo(() =>
    historyStatus({
      id: source(),
      failure: failed()?.why ?? null,
      holdsThisThread: loaded() !== undefined,
    }),
  );
  const historyError = () => failed()?.reason;
  const reloadHistory = (): void => {
    if (reloading) return;
    reloading = true;
    setFailure(null);
    setReloads((n) => n + 1);
  };
  return { loaded, fromLoaded, history, historyError, reloadHistory };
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
  // A list that lands during the history read can name a run that read began too early to
  // see. Asking for the list again gives the room time to attach to one it did see.
  let listedWhileLoading = false;
  createEffect(
    () => ({
      list: sessions(),
      id: w.currentId(),
      ready: w.history() === "ready",
      attached: w.sending() || w.activeRunId() !== null,
    }),
    ({ list, id, ready, attached }, prev) => {
      if (!prev) return;
      if (id !== prev.id) listedWhileLoading = false;
      const fresh = list !== prev.list;
      if (!ready) {
        listedWhileLoading ||= fresh;
        return;
      }
      const missed = listedWhileLoading;
      listedWhileLoading = false;
      if ((!fresh && !missed) || attached) return;
      if (!list?.find((s) => s.id === id)?.activity) return;
      if (fresh) w.reloadHistory();
      else refreshSessions();
    },
  );
}
