import {
  CONTEXT_OVERFLOW_AFTER_FOLD_DETAIL,
  CONTEXT_OVERFLOW_DETAIL,
} from "~/lib/stream";

/** Mirrored verbatim from `runs/stop.py:cancelled_phrase`: the `blocked_reason` of a turn the
 *  operator stopped. */
export const OPERATOR_STOP_DETAIL = "cancelled by the operator";

/** Mirrored verbatim from `agent/flush.py`: how the `blocked_reason` of a turn that failed
 *  begins. The error's class and HTTP status follow in brackets: `… (ModelHTTPError 429)`. */
export const ERRORED_DETAIL = "an unexpected error stopped this turn";
const ERRORED = new RegExp(
  `^${ERRORED_DETAIL}(?: \\((\\w+)(?: (\\d{3}))?\\))?$`,
);

/** Mirrored from `services/conversations/recording.py`: how the marker opens on a turn the
 *  thread went back to because redoing it wrote nothing. The stop's own reason follows. */
const UNANSWERED = [
  {
    prefix: "regenerate unanswered: ",
    act: "Regenerate",
    kept: "This is the previous answer.",
  },
  {
    prefix: "edit unanswered: ",
    act: "Edit",
    kept: "The new text is kept as another version.",
  },
];

export interface StopMarker {
  text: string;
  /** The operator's own stop, which is shown without a warning. */
  byOperator: boolean;
  /** Whether the marked turn is the one that stopped, so Continue can pick it up. */
  resumable: boolean;
}

/** Stored reasons that read as internal wording, in the operator's terms. */
const PLAIN_REASONS: Record<string, string> = {
  [CONTEXT_OVERFLOW_DETAIL]: "this thread is too long for the model",
  [CONTEXT_OVERFLOW_AFTER_FOLD_DETAIL]:
    "this thread is still too long for the model after compacting",
};

export interface StoredFailure {
  /** Null on a row stored before the class was. */
  kind: string | null;
  status: number | null;
  /** The marked turn is the answer kept from before a redo that failed. */
  redo: boolean;
}

/** What a stored reason says of a failure, or undefined for any other stop. */
export function storedFailure(
  detail: string | undefined,
): StoredFailure | undefined {
  const redo = UNANSWERED.find(({ prefix }) => detail?.startsWith(prefix));
  const found = ERRORED.exec(detail?.slice(redo?.prefix.length ?? 0) ?? "");
  if (!found) return undefined;
  const [, kind, status] = found;
  return {
    kind: kind ?? null,
    status: status ? Number(status) : null,
    redo: redo !== undefined,
  };
}

/** A stopped turn's `blocked_reason`, as the transcript words it. */
export function stopMarker(detail: string | undefined): StopMarker {
  const redo = UNANSWERED.find(({ prefix }) => detail?.startsWith(prefix));
  if (redo) {
    const stop = stopMarker(detail?.slice(redo.prefix.length));
    const said = `${stop.text[0].toLowerCase()}${stop.text.slice(1)}`;
    return {
      text: `${redo.act} ${said}. ${redo.kept}`,
      byOperator: stop.byOperator,
      resumable: false,
    };
  }
  if (detail === OPERATOR_STOP_DETAIL)
    return { text: "Stopped by you", byOperator: true, resumable: true };
  // "cancelled by a restart" says who stopped the turn; every other reason says why.
  if (detail?.startsWith("cancelled"))
    return {
      text: `Stopped${detail.slice("cancelled".length)}`,
      byOperator: false,
      resumable: true,
    };
  const reason =
    detail === undefined
      ? "a run limit was reached"
      : storedFailure(detail)
        ? "something went wrong"
        : (PLAIN_REASONS[detail] ?? detail.replace(/^stopped: /, ""));
  return { text: `Stopped: ${reason}`, byOperator: false, resumable: true };
}
