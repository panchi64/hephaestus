/** Where the open thread's history is. Kept apart from "no messages", or a thread still
 *  loading, or one that failed to, looks like a thread with nothing in it. */

import { isApiError } from "~/lib/api";
import { isPrivateLocked } from "~/features/private/api";

/** Why a read failed: `missing` is an id the backend doesn't know, `locked` a private
 *  thread refused while its area is shut, `error` anything a retry might clear. */
export type HistoryFailure = "missing" | "locked" | "error";

/** `idle` is a thread with no history to read: a new one, or the one a first turn is
 *  still creating. */
export type HistoryStatus = "idle" | "loading" | "ready" | HistoryFailure;

export function historyFailure(err: unknown): HistoryFailure {
  if (isPrivateLocked(err)) return "locked";
  return isApiError(err) && err.status === 404 ? "missing" : "error";
}

export function historyStatus(input: {
  /** The thread being read. */
  id: string | null;
  /** Why the latest read of it failed, or null. */
  failure: HistoryFailure | null;
  /** Whether the value held is this thread's: the read keeps the last thread's value
   *  while the next is in flight. */
  holdsThisThread: boolean;
}): HistoryStatus {
  if (input.id === null) return "idle";
  if (input.failure !== null) return input.failure;
  return input.holdsThisThread ? "ready" : "loading";
}
