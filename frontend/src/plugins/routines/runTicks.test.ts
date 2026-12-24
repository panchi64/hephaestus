import { describe, expect, test } from "bun:test";
import type { RecentRun, TaskRunOutcome } from "./model";
import { runTicks, runTicksLabel } from "./runTicks";

/** Written oldest first, as the strip reads; the backend sends the newest first. */
const runs = (...outcomes: (TaskRunOutcome | null)[]): RecentRun[] =>
  outcomes
    .map((outcome, i) => ({
      startedAt: `2026-12-0${i + 1}T07:00:00Z`,
      outcome,
    }))
    .reverse();
const states = (...outcomes: (TaskRunOutcome | null)[]) =>
  runTicks(runs(...outcomes)).map(({ state }) => state);

describe("a routine's recent runs", () => {
  test("a failure is hollow once a later run succeeded, and red until then", () => {
    expect(states("ok", "error", "ok", "blocked", "error")).toEqual([
      "done",
      "passed",
      "done",
      "failed",
      "failed",
    ]);
  });

  test("a stopped or skipped run is no failure, and mends none", () => {
    expect(states("error", "cancelled", "skipped")).toEqual([
      "failed",
      "passed",
      "passed",
    ]);
  });

  test("a run still going is live, and doesn't clear the failure before it", () => {
    expect(states("error", null)).toEqual(["failed", "live"]);
  });

  test("each mark says when and how, and the strip how many failed", () => {
    expect(runTicks(runs("error"))[0].label).toEndWith("· Failed");
    expect(runTicksLabel(runs("ok", "error"))).toBe("Last 2 runs, 1 failed");
    expect(runTicksLabel(runs("ok"))).toBe("Last 1 run");
  });
});
