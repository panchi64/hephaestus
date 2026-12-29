/**
 * Reconciling the optimistic transcript with what the backend persisted: read the
 * conversation's detail, then reseat from it or attach to the run it names.
 *
 * Each has an `await` in the middle, and the store it writes to belongs to whatever thread
 * is open when the answer arrives. Reseating over another thread's streaming turn freezes
 * it, so every read goes through `withFreshDetail`, which checks.
 */

import { untrack } from "solid-js";
import { toActiveRun } from "../data/summaries";
import type { ConversationDetailDTO } from "../data/wire";
import type { ActiveRun, ChatMessage } from "../model";
import { attachOptions, type ReattachOptions } from "./drive";

export interface ResumeDeps {
  /** The thread the stream is bound to *right now* — read again after every await. */
  conversationId: () => string | null;
  fetchDetail: (id: string) => Promise<ConversationDetailDTO>;
  messages: ChatMessage[];
  /** Replace the transcript wholesale from a persisted detail. */
  reseat: (detail: ConversationDetailDTO) => void;
  /** Replace only the messages from a persisted detail — what a finished run does, since
   *  the window reading and the snapshots were kept current by its own events. */
  reseatMessages: (detail: ConversationDetailDTO) => void;
  reattachRun: (runId: string, opts: ReattachOptions) => Promise<void>;
}

export interface ReconcileOptions extends Pick<ReattachOptions, "seat"> {
  /** Whether nothing is streaming. Given, the answer is dropped if that stopped being so
   *  while the thread was read. */
  onlyIfIdle?: () => boolean;
}

export interface ResumeOps {
  reseatAfterRun: () => Promise<void>;
  reattachToLiveRun: (conversationId: string) => Promise<void>;
  reconcileStaleDecision: (opts?: ReconcileOptions) => Promise<void>;
  recoverLostRun: () => Promise<void>;
  /** Re-read the thread and return the run (if it is still live) that is answering. The
   *  answer is dropped if `stillCurrent` turned false while the thread was read. */
  refetchRun: (
    runId: string,
    stillCurrent: () => boolean,
  ) => Promise<ActiveRun | null>;
}

export function createResumeOps(deps: ResumeDeps): ResumeOps {
  /** Every read below goes through here. Best-effort throughout: a failed read leaves
   *  the optimistic store in place and the next navigation or turn reconciles it. */
  const withFreshDetail = async (
    expected: string | null,
    fn: (detail: ConversationDetailDTO) => void | Promise<void>,
  ): Promise<void> => {
    if (expected === null) return;
    let detail: ConversationDetailDTO;
    try {
      detail = await deps.fetchDetail(expected);
    } catch {
      return;
    }
    // The operator switched threads while the read was in flight. Whatever this
    // answer says is about a conversation that is no longer on screen.
    if (deps.conversationId() !== expected) return;
    await fn(detail);
  };

  /** A run has ended: take the backend's account of the turn, so a later edit, pin or
   *  regenerate addresses an id the backend knows. */
  async function reseatAfterRun(): Promise<void> {
    const lenAtStart = deps.messages.length;
    await withFreshDetail(deps.conversationId(), (detail) => {
      // The operator started another turn, which reseats itself when it completes.
      if (deps.messages.length !== lenAtStart) return;
      deps.reseatMessages(detail);
    });
  }

  /** Attach to a run on this conversation that this client is not driving. */
  async function reattachToLiveRun(conversationId: string): Promise<void> {
    await withFreshDetail(conversationId, async (detail) => {
      const ar = toActiveRun(detail.active_run);
      if (ar) await deps.reattachRun(ar.id, attachOptions(ar));
    });
  }

  /** Take what a run left that this client did not follow, attaching if it is still going:
   *  a decision that 409'd because it was made elsewhere, or a turn that started unheard. */
  async function reconcileStaleDecision(
    opts: ReconcileOptions = {},
  ): Promise<void> {
    const { seat, onlyIfIdle } = opts;
    // Called from effects as well as handlers.
    const lenAtStart = untrack(() => deps.messages.length);
    await withFreshDetail(deps.conversationId(), async (detail) => {
      // A send made during the read is in neither the detail nor the run it names, and
      // reseating would drop its rows from under its stream.
      if (onlyIfIdle && (!onlyIfIdle() || deps.messages.length !== lenAtStart))
        return;
      deps.reseat(detail);
      const ar = toActiveRun(detail.active_run);
      if (ar)
        await deps.reattachRun(ar.id, {
          ...attachOptions(ar),
          ...(seat === undefined ? {} : { seat }),
        });
    });
  }

  /** A reattach folded nothing, so the run is gone (evicted, or lost to a restart): show
   *  what the backend recorded of the turn. */
  async function recoverLostRun(): Promise<void> {
    await withFreshDetail(deps.conversationId(), deps.reseat);
  }

  /** A reattach found the run's prompt missing from the transcript. Re-read once and
   *  reseat, so the row exists to seat the streaming answer after. */
  async function refetchRun(
    runId: string,
    stillCurrent: () => boolean,
  ): Promise<ActiveRun | null> {
    let found: ActiveRun | null = null;
    await withFreshDetail(deps.conversationId(), (detail) => {
      // Another drive is streaming into a bubble the detail does not hold.
      if (!stillCurrent()) return;
      deps.reseat(detail);
      const ar = toActiveRun(detail.active_run);
      if (ar?.id === runId) found = ar;
    });
    return found;
  }

  return {
    reseatAfterRun,
    reattachToLiveRun,
    reconcileStaleDecision,
    recoverLostRun,
    refetchRun,
  };
}
