/** The one table of run states and their words, for threads, sub-agents, host commands and
 *  routines. */

import { ACTION_TONES, type ActionTone, type Status } from "~/ui";

/** `awaiting_input` is parked on the operator. */
export type ChatActivity = "queued" | "running" | "awaiting_input";
/** How the last terminal run ended. Absent means unknown, not idle or never run: it comes
 *  from a bounded in-memory registry. */
export type ChatOutcome = "done" | "error" | "blocked" | "cancelled";
export type RunState = ChatActivity | ChatOutcome;
/** A thread's states, plus the endings only a host command or a routine run has. */
export type StatusState = RunState | "denied" | "skipped";

export interface RailSource {
  activity?: ChatActivity;
  awaitingKind?: ActionTone;
  agentsWorking?: number;
  agentsWaiting?: number;
}

/** The rail's mark from the run or its sub-agents, which outlive it. A sub-agent needing the
 *  operator outranks all but the thread's own ask. */
export function railActivity(
  s: RailSource,
): Pick<RailSource, "activity" | "awaitingKind"> {
  if (s.activity !== "awaiting_input" && s.agentsWaiting)
    return { activity: "awaiting_input", awaitingKind: "approval" };
  return {
    activity: s.activity ?? (s.agentsWorking ? "running" : undefined),
    awaitingKind: s.awaitingKind,
  };
}

export interface RunStateSpec {
  /** The status word, in sentence case. */
  word: string;
  /** The mono readout (design §2); an ask names its kind. */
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
    word: "Queued",
    readout: "QUEUED",
    spoken: "queued",
    status: "queue",
    live: true,
    loud: true,
  },
  running: {
    word: "Running",
    readout: "RUNNING",
    spoken: "running",
    status: "info",
    live: true,
    loud: true,
  },
  awaiting_input: {
    word: "Waiting",
    readout: ACTION_TONES.approval.readout,
    spoken: ACTION_TONES.approval.spoken,
    status: ACTION_TONES.approval.status,
    live: true,
    loud: true,
  },
  done: {
    word: "Done",
    readout: "DONE",
    spoken: "finished",
    status: "nominal",
    live: false,
    loud: false,
  },
  error: {
    word: "Failed",
    readout: "FAILED",
    spoken: "ended in an error",
    status: "alert",
    live: false,
    loud: true,
  },
  blocked: {
    word: "Limit reached",
    readout: "LIMIT REACHED",
    spoken: "stopped at a limit",
    status: "warn",
    live: false,
    loud: true,
  },
  cancelled: {
    word: "Stopped",
    readout: "STOPPED",
    spoken: "stopped",
    status: "idle",
    live: false,
    loud: false,
  },
  denied: {
    word: "Denied",
    readout: "DENIED",
    spoken: "denied",
    status: "idle",
    live: false,
    loud: false,
  },
  skipped: {
    word: "Skipped",
    readout: "SKIPPED",
    spoken: "skipped",
    status: "idle",
    live: false,
    loud: false,
  },
} satisfies Record<StatusState, RunStateSpec>;

/** A run parked on the operator reports in its ask's tone; no kind reads as an approval. */
export function runStateSpec(
  state: StatusState,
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

export type SubagentRunStatus =
  | "running"
  | "queued"
  | "blocked"
  | "done"
  | "failed"
  | "cancelled"
  | "stopped";

const SUBAGENT_STATES: Record<SubagentRunStatus, RunState> = {
  running: "running",
  queued: "queued",
  blocked: "awaiting_input",
  done: "done",
  failed: "error",
  cancelled: "cancelled",
  stopped: "cancelled",
};

export function subagentRunState(status: SubagentRunStatus): RunState {
  return SUBAGENT_STATES[status];
}

export type CommandRunPhase =
  "pending" | "running" | "ok" | "error" | "denied" | "stale";

const COMMAND_STATES: Record<CommandRunPhase, StatusState | undefined> = {
  pending: "awaiting_input",
  running: "running",
  ok: "done",
  error: "error",
  denied: "denied",
  stale: undefined,
};

/** `undefined` for a command decided elsewhere, whose result isn't known here. */
export function commandRunState(
  phase: CommandRunPhase,
): StatusState | undefined {
  return COMMAND_STATES[phase];
}

export type RoutineRunOutcome =
  "ok" | "error" | "blocked" | "cancelled" | "skipped";

const ROUTINE_STATES: Record<RoutineRunOutcome, StatusState> = {
  ok: "done",
  error: "error",
  blocked: "blocked",
  cancelled: "cancelled",
  skipped: "skipped",
};

/** A run with no outcome yet is still going. */
export function routineRunState(
  outcome: RoutineRunOutcome | null,
): StatusState {
  return outcome === null ? "running" : ROUTINE_STATES[outcome];
}
