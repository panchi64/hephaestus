/**
 * The run's own lifecycle: it started, took a step, reported its metrics, hit a limit,
 * failed, ended. These frames change the run's state and the turn's terminal marker, not
 * its content.
 */

import { CONTEXT_OVERFLOW_AFTER_FOLD_DETAIL } from "~/lib/stream";
import type { RunEvent } from "~/lib/stream";
import { toast } from "~/ui";
import { ERRORED_DETAIL } from "../../data/stopMarker";
import { toStats } from "../../data/summaries";
import {
  plainFailure,
  rememberFailure,
  UNKNOWN_FAILURE,
  type RunFailure,
} from "../../runFailure";
import { dropPreparing } from "../patch";
import { markStopped } from "../stopped";
import { dropLiveFolds, FOLD_RUN_KIND } from "./compaction";
import type { FoldContext } from "./types";

/** A compaction has no turn to show its details on, so its toast carries the reason. */
function failureToast(failure: RunFailure, runKind: string | null): string {
  const plain = plainFailure(failure);
  if (runKind === FOLD_RUN_KIND)
    return `Couldn't compact this thread. ${plain?.said ?? failure.message}`;
  return plain
    ? `${plain.said} ${plain.next}`
    : `${UNKNOWN_FAILURE.said} ${failure.message}`.trim();
}

/** Names the control that answers it, which a turn already compacted isn't offered. */
const contextToast = (detail: string | null | undefined): string =>
  detail === CONTEXT_OVERFLOW_AFTER_FOLD_DETAIL
    ? "This thread is still too long for the model after compacting. Edit or rewind an earlier message, or start a new thread."
    : "This thread is too long for the model. Use Compact and retry on the stopped turn to go on.";

/** Fold one lifecycle event; false when the event is not in this family. */
export function foldLifecycle(ev: RunEvent, c: FoldContext): boolean {
  const { deps, assistantId, announce } = c;
  const { patchById, setMessages } = deps;
  switch (ev.type) {
    case "run.error": {
      const failure = { kind: ev.kind, message: ev.message };
      if (announce) toast.error(failureToast(failure, deps.state.runKind));
      patchById(assistantId, (m) => {
        m.streaming = false;
        m.retrying = false;
      });
      rememberFailure(assistantId, failure);
      setMessages((list) => {
        markStopped(list, assistantId, ERRORED_DETAIL, (id) =>
          rememberFailure(id, failure),
        );
      });
      deps.setErrored(true);
      deps.setRunQueue?.(null);
      return true;
    }
    case "run.metrics":
      // Null clears a stale reading (a windowless model, or no usage reported). A frame
      // with no `context` field says nothing about the window.
      if (ev.context !== undefined) deps.setUsage(ev.context);
      deps.setStats(toStats(ev));
      return true;
    case "limit.notice":
      // "verify" notes a re-attempt and stops nothing. "continue" is a model request that
      // failed and is being sent again. The rest stopped the run.
      if (ev.limit === "continue") {
        patchById(assistantId, (m) => {
          m.retrying = true;
        });
        if (announce) toast.info(ev.message);
      } else if (announce && ev.limit === "context") {
        toast.error(contextToast(ev.detail));
      } else if (announce && ev.limit !== "verify") {
        toast.error(ev.message);
      }
      return true;
    case "run.ended":
      patchById(assistantId, (m) => {
        m.retrying = false;
        dropPreparing(m);
      });
      // Marked on the turn, since the limit.notice toast alone vanishes.
      if (ev.outcome === "blocked")
        patchById(assistantId, (m) => {
          m.blocked = true;
          m.blockedDetail = ev.detail ?? undefined;
        });
      // A fold still in flight here never landed, and its raw working is not a summary.
      setMessages(dropLiveFolds);
      // On the run's kind, not on whether a live fold was dropped: one that declines before
      // it announces itself has none, and still owes the operator its reason.
      if (
        announce &&
        deps.state.runKind === FOLD_RUN_KIND &&
        ev.outcome === "blocked" &&
        ev.detail
      )
        toast.info(ev.detail);
      // Spent: the next run announces its own kind, and one attached past its
      // `run.started` must not inherit this one's.
      deps.state.runKind = null;
      deps.setRunClock?.(() => null);
      deps.setRunQueue?.(null);
      return true;
    case "run.queued":
      deps.setRunQueue?.({
        endpoint: ev.endpoint,
        position: ev.position,
        canPause: ev.can_pause,
      });
      return true;
    case "run.dequeued":
      deps.setRunQueue?.(null);
      return true;
    case "run.started":
      deps.state.runKind = ev.kind;
      deps.setRunQueue?.(null);
      deps.setRunClock?.(() => ({ startedAt: ev.ts, step: null }));
      return true;
    case "step.started":
      // Only onto a clock this run started: a reattach past `run.started` has no
      // start instant to pair the step with, and a step alone is not a clock.
      deps.setRunClock?.((prev) => prev && { ...prev, step: ev.index });
      patchById(assistantId, (m) => dropPreparing(m));
      return true;
    // step.completed: no store change
    default:
      return false;
  }
}
