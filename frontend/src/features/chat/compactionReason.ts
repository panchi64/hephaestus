/** What triggered a fold, in the words the panel reports it with.
 *
 *  The panel of a running fold and the checkpoint it settles into both use these, so that they
 *  read as one event. They name the trigger as a fact, in the machine register (design §2),
 *  and don't address the operator.
 */

import type { CompactionReason } from "./model";

/** The trigger, named as the panel's own row value. */
const CAUSE: Record<CompactionReason, string> = {
  threshold: "threshold reached",
  overflow: "the endpoint refused the request as too long",
  manual: "manual trigger",
};

/** Narrow a wire string to a reason this file can actually word, or `undefined`.
 *
 *  The cold read carries the reason as a plain string (it is read back off a stored
 *  message, so a checkpoint folded before the backend recorded one has none, and a
 *  future backend could name a trigger this build has never heard of). Both cases have
 *  the same right answer: fall back to the ordinary trigger rather than trusting the
 *  string through, which would print a raw enum id at the operator.
 *
 *  `Object.hasOwn`, not `in`: the value is a wire string, and `in` would accept
 *  `"toString"` and hand back a `CAUSE` lookup that is a function. */
export function asCompactionReason(
  value: string | null | undefined,
): CompactionReason | undefined {
  return value && Object.hasOwn(CAUSE, value)
    ? (value as CompactionReason)
    : undefined;
}

export function compactionReasonCause(reason: CompactionReason): string {
  return CAUSE[reason];
}
