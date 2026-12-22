/**
 * A thread's run state and its wording, shared by the rail, the composer's line and the
 * recap.
 */

import { ACTION_TONES, type ActionTone, type Status } from "~/ui";
import type { ChatActivity, ChatOutcome, ChatSummary } from "./model";

/** The rail's mark from the run or its sub-agents, which outlive it. A sub-agent needing the
 *  operator outranks all but the thread's own ask. */
export function railActivity(
  s: Pick<
    ChatSummary,
    "activity" | "awaitingKind" | "agentsWorking" | "agentsWaiting"
  >,
): Pick<ChatSummary, "activity" | "awaitingKind"> {
  if (s.activity !== "awaiting_input" && s.agentsWaiting)
    return { activity: "awaiting_input", awaitingKind: "approval" };
  return {
    activity: s.activity ?? (s.agentsWorking ? "running" : undefined),
    awaitingKind: s.awaitingKind,
  };
}

export type RunState = ChatActivity | ChatOutcome;

export interface RunStateSpec {
  /** The mono readout (design §2). */
  readout: string;
  /** For screen readers: colour alone must not carry state (design §12). */
  spoken: string;
  status: Status;
  /** Still in flight: the clock ticks and the dot pulses. */
  live: boolean;
  /** Colours the rail row's edge: only live work and endings that need the operator, so the
   *  marked rows stay findable (design §5, §10.15). */
  loud: boolean;
}

const SPECS = {
  queued: {
    readout: "QUEUED",
    spoken: "queued",
    status: "queue",
    live: true,
    loud: true,
  },
  running: {
    readout: "RUNNING",
    spoken: "running",
    status: "info",
    live: true,
    loud: true,
  },
  awaiting_input: {
    readout: ACTION_TONES.approval.readout,
    spoken: ACTION_TONES.approval.spoken,
    status: ACTION_TONES.approval.status,
    live: true,
    loud: true,
  },
  done: {
    readout: "DONE",
    spoken: "finished",
    status: "nominal",
    live: false,
    loud: false,
  },
  error: {
    readout: "FAILED",
    spoken: "ended in an error",
    status: "alert",
    live: false,
    loud: true,
  },
  blocked: {
    readout: "BLOCKED",
    spoken: "stopped at a limit",
    status: "warn",
    live: false,
    loud: true,
  },
  cancelled: {
    readout: "CANCELLED",
    spoken: "cancelled",
    status: "idle",
    live: false,
    loud: false,
  },
} satisfies Record<RunState, RunStateSpec>;

/** A run parked on the operator reports in its ask's tone; no kind reads as an approval. */
export function runStateSpec(
  state: RunState,
  awaiting?: ActionTone,
): RunStateSpec {
  const spec = SPECS[state];
  if (state !== "awaiting_input" || !awaiting) return spec;
  const tone = ACTION_TONES[awaiting];
  return {
    ...spec,
    readout: tone.readout,
    spoken: tone.spoken,
    status: tone.status,
  };
}

/** `activity` wins: a thread sent to again carries both. `undefined` is ordinary, since the
 *  run registry is bounded. */
export function resolveRunState(
  activity: ChatActivity | undefined,
  lastOutcome: ChatOutcome | undefined,
): RunState | undefined {
  return activity ?? lastOutcome;
}
