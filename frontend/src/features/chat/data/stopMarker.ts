import {
  CONTEXT_OVERFLOW_AFTER_FOLD_DETAIL,
  CONTEXT_OVERFLOW_DETAIL,
} from "~/lib/stream";

/** Mirrored verbatim from `runs/stop.py:cancelled_phrase`: the `blocked_reason` of a turn the
 *  operator stopped. */
export const OPERATOR_STOP_DETAIL = "cancelled by the operator";

export interface StopMarker {
  text: string;
  /** The operator's own stop, which is shown without a warning. */
  byOperator: boolean;
}

/** Stored reasons that read as internal wording, in the operator's terms. */
const PLAIN_REASONS: Record<string, string> = {
  [CONTEXT_OVERFLOW_DETAIL]: "this thread is too long for the model",
  [CONTEXT_OVERFLOW_AFTER_FOLD_DETAIL]:
    "this thread is still too long for the model after compacting",
  "an unexpected error stopped this turn": "something went wrong",
};

/** A stopped turn's `blocked_reason`, as the transcript words it. */
export function stopMarker(detail: string | undefined): StopMarker {
  if (detail === OPERATOR_STOP_DETAIL)
    return { text: "Stopped by you", byOperator: true };
  // "cancelled by a restart" says who stopped the turn; every other reason says why.
  if (detail?.startsWith("cancelled"))
    return {
      text: `Stopped${detail.slice("cancelled".length)}`,
      byOperator: false,
    };
  const reason =
    detail === undefined
      ? "a run limit was reached"
      : (PLAIN_REASONS[detail] ?? detail.replace(/^stopped: /, ""));
  return { text: `Stopped: ${reason}`, byOperator: false };
}
