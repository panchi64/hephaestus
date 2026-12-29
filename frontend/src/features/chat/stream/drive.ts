/**
 * Drives one run's SSE to its end, and reattaches to one that got away.
 *
 * Detached is not ended: the run may be alive server-side, so teardown is skipped and
 * `sending` and the run id stay set until a cancel, supersede or reattach.
 */

import { createSignal, flush, onCleanup, type Accessor } from "solid-js";
import { StreamDetachedError, streamRun, type RunEvent } from "~/lib/stream";
import { toast } from "~/ui";
import { isPrivateLocked } from "~/features/private/api";
import { couldnt } from "../couldnt";
import type { ActiveRun, ChatMessage } from "../model";
import type { TranscriptSetter } from "./branching";
import { FOLD_RUN_KIND, type FoldState } from "./fold";
import { nextId, type PatchById } from "./patch";
import { createReplayGate } from "./replayGate";

export interface RunDriveDeps {
  messages: ChatMessage[];
  setMessages: TranscriptSetter;
  patchById: PatchById;
  /** Makes every transcript write inside it one render; see `createTranscript`. */
  inOneWrite: (run: () => void) => void;
  /** The run-scoped bookkeeping, shared by reference with the folder. */
  state: FoldState;
  /** `epoch` is the drive's own; the fold drops an event whose epoch is not current. */
  foldEvent: (assistantId: string, ev: RunEvent, epoch: number) => void;
  /** `resumed` marks a turn picked up rather than sent; see `ReattachOptions.seat`. */
  setSending: (value: boolean, resumed?: boolean) => void;
  setErrored: (value: boolean) => void;
  titlePending: Accessor<boolean>;
  setTitlePending: (value: boolean) => void;
  /** Reveal the thread's auto-title once the backend has finished writing it. */
  collectTitle: (conversationId: string) => Promise<void>;
  /** Whether the run's events left something queued that a turn will be started for. */
  deliveryDue: () => boolean;
  /** Read the inbox again, and pick up the turn the backend starts for what was queued
   *  (`due`, as the run left it, or anything the read finds). */
  followQueued: (due: boolean) => Promise<void>;
  /** The thread the stream is bound to, read once a turn has settled. */
  conversationId: () => string | null;
  /** Reseat the transcript from the backend's rows once the run has ended — the turn's
   *  ids, versions and stop marker are the backend's. Late-bound: the reconcilers need
   *  `reattachRun`, so they are built after this and reached through a thunk. */
  reseatAfterRun: () => Promise<void>;
  /** Render what the backend has when a reattach folds nothing. Late-bound for the
   *  same reason. */
  recoverLostRun: () => Promise<void>;
  /** Re-read the thread when the row a reattach needs to seat after is not in the
   *  transcript, returning the run as the backend now describes it. Late-bound too. */
  refetchRun: (
    runId: string,
    stillCurrent: () => boolean,
  ) => Promise<ActiveRun | null>;
  onConversationStarted?: (id: string) => void;
  onTurnComplete?: () => void;
  /** The backend refuses the run because the Private area is locked. Resolves once the
   *  client has caught up with the lock. */
  onRefusedByLock: () => Promise<void>;
}

/** Where a reattach replays from, and — when the caller knows it — what kind of run it
 *  is. Without a kind the reattach falls back to the kind the stream last saw. */
export interface ReattachOptions {
  fromSeq: number;
  kind?: string;
  /** The last event that had already happened when the attach was decided — events up
   *  to it are history being caught up on, and fold without announcing themselves. */
  replayThrough?: number;
  /** The persisted row the run is answering. A reattach that has no streaming bubble of
   *  its own seats a fresh one directly after this row. */
  promptMessageId?: string | null;
  /** The run answers the operator's own message (a queued send the backend started), so
   *  the transcript seats it as it would a send. Otherwise the turn counts as resumed. */
  seat?: boolean;
}

/** How to attach to a run the persisted detail reports as active: replay its whole
 *  buffer, and treat everything the detail already knew about as history. */
export function attachOptions(run: ActiveRun): ReattachOptions {
  return {
    fromSeq: 0,
    kind: run.kind,
    replayThrough: run.lastSeq,
    promptMessageId: run.promptMessageId,
  };
}

/** Where a run's streaming answer belongs in the transcript: directly after the row it
 *  answers, which the backend names. `null` when that row is not in the transcript (or
 *  the run names none) — the caller re-reads the thread rather than guessing a place. */
export function seatAfterPrompt(
  messages: readonly ChatMessage[],
  promptMessageId: string | null | undefined,
): number | null {
  if (!promptMessageId) return null;
  const at = messages.findIndex((m) => m.id === promptMessageId);
  return at < 0 ? null : at + 1;
}

/** Settle the title throbber when a run ends: a title that lands after the stream closed is
 *  never announced on it, and after a thread switch the throbber is another thread's. */
export async function awaitLateTitle(
  conversationId: string | null,
  deps: Pick<
    RunDriveDeps,
    "titlePending" | "setTitlePending" | "collectTitle" | "conversationId"
  >,
): Promise<void> {
  if (!deps.titlePending() || conversationId === null) {
    deps.setTitlePending(false);
    return;
  }
  try {
    await deps.collectTitle(conversationId);
  } catch {
    // Cosmetic: the rail picks the name up on its next refresh.
  } finally {
    if (deps.conversationId() === conversationId) deps.setTitlePending(false);
  }
}

export interface RunDrive {
  /** True while the live run's transport is detached (reconnect budget exhausted) —
   *  the run may still be alive server-side, awaiting a re-attach rather than over. */
  detached: Accessor<boolean>;
  /** True while a reattach (replay from a known run) is folding in — drives the
   *  "RESYNCING…" affordance, distinct from a fresh turn's `sending`. */
  reattaching: Accessor<boolean>;
  driveRun: (
    runId: string,
    assistantId: string,
    wasNew?: boolean,
    fromSeq?: number,
    onConnected?: () => void,
    replayThrough?: number,
  ) => Promise<void>;
  reattachRun: (runId: string, opts: ReattachOptions) => Promise<void>;
  /** Take ownership away from whatever drive is running: abort its reader and
   *  orphan its teardown, because the caller is about to own this state. */
  supersede: () => void;
  /** Stop reading, but leave the running drive's teardown to it — the turn is over
   *  and still has to be settled and reconciled. Resolves once another turn can start,
   *  without waiting for the reconcile, which skips a transcript that has moved on. */
  stop: () => Promise<void>;
}

export function createRunDrive(deps: RunDriveDeps): RunDrive {
  const [detached, setDetachedSignal] = createSignal(false);
  // Mirrors `detached` for `reattachRun`, which reads it as soon as the drive returns.
  let isDetached = false;
  const setDetached = (value: boolean): void => {
    isDetached = value;
    setDetachedSignal(value);
  };
  const [reattaching, setReattaching] = createSignal(false);
  let controller: AbortController | null = null;
  // A drive whose generation is stale skips its teardown, so it can't clear state or refetch
  // out from under the drive or thread that replaced it.
  let driveGen = 0;
  // The owner is gone, so a reader opened by a read still in flight would never be closed.
  let disposed = false;
  // Lets `supersede` tell leaving a live turn from merely switching threads.
  let inFlight = false;
  // Settles once the latest drive has let go of the room, before it re-reads the thread.
  let ended: Promise<void> = Promise.resolve();
  // A new thread's id awaiting adoption. Shared across drives, since a reattach replaces the
  // drive that started the turn and is the one that sees it end.
  let pendingAdoption: string | null = null;

  /** Drive a started run to completion, folding its events onto `assistantId`. `wasNew` marks
   *  a freshly created conversation, whose id is then adopted. */
  async function driveRun(
    runId: string,
    assistantId: string,
    wasNew = false,
    fromSeq?: number,
    onConnected?: () => void,
    replayThrough = 0,
  ): Promise<void> {
    if (disposed) return;
    const myGen = ++driveGen;
    let released = (): void => {};
    ended = new Promise((resolve) => {
      released = resolve;
    });
    inFlight = true;
    if (wasNew) pendingAdoption = deps.conversationId();
    // The fold listens to this drive and no other from here on.
    deps.state.epoch = myGen;
    deps.state.replayThrough = replayThrough;
    deps.state.activeRunId = runId;
    deps.setErrored(false);
    setDetached(false);
    // Each run restarts its sequence at 1, so a mark carried over would drop its first events.
    deps.state.maxFoldedSeq = fromSeq ?? 0;
    // A `message.injected` boundary retargets this as the run's segments split.
    deps.state.foldTarget = assistantId;
    deps.patchById(assistantId, (m) => {
      m.runId = runId;
      m.detached = false;
    });
    let connected = false;
    let shown = false;
    let detachedNow = false;
    // Keeps `activeRunId` and `sending`: the visibility and online listeners reattach by them.
    const detach = (): void => {
      setDetached(true);
      deps.patchById(deps.state.foldTarget ?? assistantId, (m) => {
        m.streaming = false;
        m.queued = false;
        m.detached = true;
      });
    };
    const gate = createReplayGate(replayThrough, (events) => {
      if (myGen !== driveGen) return;
      deps.inOneWrite(() => {
        for (const ev of events) deps.foldEvent(assistantId, ev, myGen);
      });
      // A reattach's "RESYNCING…" badge drops once what it caught up on is on screen,
      // not when the backlog starts arriving.
      if (!shown) {
        shown = true;
        onConnected?.();
      }
    });
    try {
      // A reader dropped unaborted keeps its connection, and a browser allows six in all.
      controller?.abort();
      controller = new AbortController();
      try {
        await streamRun(runId, {
          signal: controller.signal,
          fromSeq,
          onEvent: (ev: RunEvent) => {
            // Superseded between the read and here: the bubble and the fold belong to
            // whatever took over.
            if (myGen !== driveGen) return;
            // The first frame (of any kind) is the queued→streaming transition: the
            // backend only starts emitting once the run clears the concurrency semaphore.
            if (!connected) {
              connected = true;
              deps.patchById(assistantId, (m) => (m.queued = false));
            }
            gate.push(ev);
          },
        });
      } finally {
        gate.flush();
      }
    } catch (err) {
      if (myGen !== driveGen) {
        // superseded — nothing to surface
      } else if (err instanceof StreamDetachedError) {
        detachedNow = true;
        detach();
        toast.error(
          "Connection lost. The reply may still be running. Use Reconnect on the turn to follow it.",
        );
      } else if (isPrivateLocked(err)) {
        // No teardown: it reads the thread back, which is refused too.
        detachedNow = true;
        await deps.onRefusedByLock();
        // The lock takes the thread off screen, which supersedes this drive.
        flush();
        if (myGen === driveGen) detach();
      } else {
        toast.error(couldnt("follow the reply", err));
      }
    } finally {
      // No teardown when superseded (the state is another drive's) or detached (not over).
      const reconciled =
        myGen === driveGen && !detachedNow ? tearDown(assistantId) : undefined;
      released();
      await reconciled;
    }
  }

  /** End the turn on screen, then take the backend's account of it. Everything before the
   *  first await belongs to this turn alone: `stop` lets the next one start right after. */
  async function tearDown(assistantId: string): Promise<void> {
    inFlight = false;
    deps.state.activeRunId = null;
    deps.patchById(deps.state.foldTarget ?? assistantId, (m) => {
      m.streaming = false;
      m.detached = false;
      m.queued = false; // covers a resolve with no frames ever folded
    });
    // Commits the last chunk's signal writes (the title) before they are read below.
    flush();
    // Read before any await: by the time the transcript is reseated the backend may
    // have emptied the queue into the turn this has to go looking for.
    const due = deps.deliveryDue();
    deps.setSending(false);
    const conversationId = deps.conversationId();
    void awaitLateTitle(conversationId, deps);
    // Not `wasNew`: a reattach that took this turn over was never told the thread is new.
    if (pendingAdoption !== null && pendingAdoption === conversationId) {
      deps.onConversationStarted?.(conversationId);
    }
    pendingAdoption = null;
    deps.onTurnComplete?.();
    // The live messages carry client ids and no version count, so without this the ‹k/n›
    // cycler never appears and a later edit or delete would address an unknown id.
    await deps.reseatAfterRun();
    await deps.followQueued(due);
  }

  /** Reattach to a run and fold what was missed. A resume replays after `fromSeq`; a cold
   *  read has no answer turn yet, so one is seeded after the row the backend names. */
  async function reattachRun(
    runId: string,
    opts: ReattachOptions,
  ): Promise<void> {
    if (disposed) return;
    // Abort a stalled/old reader first so it can't keep folding beside the new one
    // (its drive is superseded by the generation bump inside the next driveRun).
    controller?.abort();
    controller = null;
    // A steered run splits into segments sharing a runId; only the last is live. A compaction
    // gets `""`: its frames seat their own turn, and a seeded one would stay an empty bubble.
    let assistantId =
      (opts.kind ?? deps.state.runKind) === FOLD_RUN_KIND
        ? ""
        : deps.messages.findLast(
            (m) => m.runId === runId && m.role === "assistant",
          )?.id;
    const seeded = assistantId === undefined;
    if (assistantId === undefined) {
      assistantId = nextId("a");
      let at = seatAfterPrompt(deps.messages, opts.promptMessageId);
      if (at === null) {
        // The run began after the transcript was loaded, so re-read once; still missing
        // (no prompt on record yet) means append.
        const genAtRead = driveGen;
        const stillCurrent = (): boolean => driveGen === genAtRead;
        const live = await deps.refetchRun(runId, stillCurrent);
        // Another drive took over, or the operator moved on: seating now would plant a second
        // bubble, or one in another thread.
        if (!stillCurrent()) return;
        at =
          seatAfterPrompt(deps.messages, live?.promptMessageId) ??
          deps.messages.length;
      }
      const assistantMsg: ChatMessage = {
        id: assistantId,
        role: "assistant",
        content: "",
        blocks: [],
        streaming: true,
        runId,
        createdAt: new Date().toISOString(),
      };
      deps.setMessages((m) => {
        m.splice(at, 0, assistantMsg);
      });
    } else if (assistantId) {
      deps.patchById(assistantId, (m) => {
        m.streaming = true;
        m.detached = false;
      });
    }
    deps.setSending(true, !opts.seat);
    setReattaching(true);
    // Clears RESYNCING on the first folded event; the finally is the safety net
    // for a reattach that never connects (e.g. an immediate 404).
    const driving = driveRun(
      runId,
      assistantId,
      false,
      opts.fromSeq,
      () => setReattaching(false),
      opts.replayThrough,
    );
    const myGen = driveGen;
    try {
      await driving;
    } finally {
      setReattaching(false);
    }
    // Superseded: what is on screen belongs to another drive, or another thread.
    if (myGen !== driveGen) return;
    // Not when detached: the run may be alive, and reseating from a reply-less read would
    // discard the reattach affordance.
    if (!isDetached && seeded && deps.state.maxFoldedSeq === opts.fromSeq)
      await deps.recoverLostRun();
  }

  onCleanup(() => {
    controller?.abort();
    disposed = true;
    // The view went, not the run: a teardown would find it live and attach to it again.
    driveGen++;
  });

  return {
    detached,
    reattaching,
    driveRun,
    reattachRun,
    supersede: () => {
      controller?.abort();
      controller = null;
      // Orphan the in-flight drive's teardown, and move the fold's epoch with it so a
      // frame already read for that drive is dropped rather than folded into whatever
      // the room is bound to next.
      deps.state.epoch = ++driveGen;
      setReattaching(false);
      setDetached(false);
      // The skipped teardown would have refreshed the list. The id is not adopted: that
      // would seat the operator back on the thread they just left.
      pendingAdoption = null;
      if (inFlight) {
        inFlight = false;
        deps.onTurnComplete?.();
      }
    },
    stop: () => {
      controller?.abort();
      controller = null;
      setDetached(false);
      return ended;
    },
  };
}
