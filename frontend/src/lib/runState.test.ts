import { describe, expect, test } from "bun:test";
import {
  commandRunState,
  railActivity,
  routineRunState,
  runStateSpec,
  subagentRunState,
  type RunState,
} from "./runState";

describe("a thread whose sub-agents go on without it", () => {
  test("reads as waiting when one needs the operator, even mid-run", () => {
    const waiting = { activity: "awaiting_input", awaitingKind: "approval" };
    expect(railActivity({ agentsWorking: 2, agentsWaiting: 1 })).toEqual(
      waiting as ReturnType<typeof railActivity>,
    );
    expect(
      railActivity({ activity: "running", agentsWaiting: 1 }).activity,
    ).toBe("awaiting_input");
  });

  test("an ask of the thread's own keeps its kind", () => {
    expect(
      railActivity({
        activity: "awaiting_input",
        awaitingKind: "question",
        agentsWaiting: 1,
      }).awaitingKind,
    ).toBe("question");
  });

  test("reads as running while any works, and as idle once none does", () => {
    expect(railActivity({ agentsWorking: 1 }).activity).toBe("running");
    expect(railActivity({ agentsWorking: 0 }).activity).toBeUndefined();
  });
});

describe("a run parked on the operator", () => {
  test("reads as an approval when no kind is known", () => {
    const spec = runStateSpec("awaiting_input");
    expect(spec.readout).toBe("NEEDS APPROVAL");
    expect(spec.status).toBe("warn");
  });

  test("a question reads in the info tone", () => {
    const spec = runStateSpec("awaiting_input", "question");
    expect(spec.readout).toBe("QUESTION");
    expect(spec.status).toBe("info");
    expect(spec.live).toBe(true);
  });

  test("a conflict reads in the alert tone", () => {
    const spec = runStateSpec("awaiting_input", "alert");
    expect(spec.readout).toBe("NEEDS DECISION");
    expect(spec.status).toBe("alert");
  });

  test("the kind changes nothing for any other state", () => {
    expect(runStateSpec("running", "question")).toEqual(
      runStateSpec("running"),
    );
  });
});

describe("the status words", () => {
  const word = (state: RunState) => runStateSpec(state).word;

  test("one word per state, running in the info tone", () => {
    const states: RunState[] = [
      "queued",
      "running",
      "awaiting_input",
      "done",
      "error",
      "cancelled",
      "blocked",
    ];
    expect(states.map(word)).toEqual([
      "Queued",
      "Running",
      "Waiting",
      "Done",
      "Failed",
      "Stopped",
      "Limit reached",
    ]);
    expect(runStateSpec("running").status).toBe("info");
  });

  test("a sub-agent cut off early reads as stopped", () => {
    expect(word(subagentRunState("stopped"))).toBe("Stopped");
    expect(word(subagentRunState("cancelled"))).toBe("Stopped");
    expect(word(subagentRunState("blocked"))).toBe("Waiting");
    expect(word(subagentRunState("failed"))).toBe("Failed");
  });

  test("host command phases map onto the same words", () => {
    expect(commandRunState("pending")).toBe("awaiting_input");
    expect(commandRunState("ok")).toBe("done");
    expect(commandRunState("denied")).toBe("denied");
    expect(commandRunState("stale")).toBeUndefined();
  });

  test("a routine run with no outcome is running", () => {
    expect(routineRunState(null)).toBe("running");
    expect(routineRunState("ok")).toBe("done");
    expect(routineRunState("blocked")).toBe("blocked");
    expect(routineRunState("skipped")).toBe("skipped");
  });

  test("a denial and a skipped run keep their own quiet words", () => {
    for (const [state, text] of [
      ["denied", "Denied"],
      ["skipped", "Skipped"],
    ] as const) {
      expect(runStateSpec(state)).toMatchObject({
        word: text,
        status: "idle",
        live: false,
        loud: false,
      });
    }
  });
});
