import { dateTime, plural } from "~/lib/format";
import { routineRunState, runStateSpec } from "~/lib/runState";
import type { Tick, TickState } from "~/ui";
import type { RecentRun, TaskRunOutcome } from "./model";

const FAILURES: ReadonlySet<TaskRunOutcome> = new Set(["error", "blocked"]);

/** A routine's latest runs as marks, oldest first. A failure stands until a later run
 *  succeeds; one stopped or skipped is neither good nor bad news. */
export function runTicks(newestFirst: RecentRun[]): Tick[] {
  let recovered = false;
  const stateOf = (outcome: TaskRunOutcome | null): TickState => {
    if (outcome === null) return "live";
    if (outcome === "ok") {
      recovered = true;
      return "done";
    }
    return FAILURES.has(outcome) && !recovered ? "failed" : "passed";
  };
  return newestFirst
    .map(({ startedAt, outcome }) => ({
      state: stateOf(outcome),
      label: `${dateTime(startedAt)} · ${runStateSpec(routineRunState(outcome)).word}`,
    }))
    .reverse();
}

/** What `runTicks` shows, in words. */
export function runTicksLabel(runs: RecentRun[]): string {
  const failed = runs.filter(
    ({ outcome }) => outcome !== null && FAILURES.has(outcome),
  ).length;
  const count = `Last ${plural(runs.length, "run")}`;
  return failed > 0 ? `${count}, ${failed} failed` : count;
}
