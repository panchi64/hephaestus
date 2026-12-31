import type { Status } from "~/ui";
import { commandRunState, runStateSpec } from "~/lib/runState";
import type { HostCommand, HostCommandPhase } from "./model";

/** How a command's phase reads, in the transcript and in the Commands view. A phase with no
 *  state here was settled in another window. */
export function commandFlag(phase: HostCommandPhase): {
  status: Status;
  label: string;
} {
  const state = commandRunState(phase);
  if (!state) return { status: "idle", label: "Decided elsewhere" };
  const { status, word } = runStateSpec(state);
  return { status, label: word };
}

/** The phase's flag, plus how the command ended: a non-zero exit code, or a timeout. */
export function commandOutcome(
  command: Pick<HostCommand, "phase" | "exitCode" | "timedOut">,
): { status: Status; label: string } {
  if (command.timedOut) return { status: "alert", label: "Timed out" };
  const flag = commandFlag(command.phase);
  return command.exitCode
    ? { ...flag, label: `${flag.label} · exit ${command.exitCode}` }
    : flag;
}

/** About as much as a dozen lines hold; one line of minified output can be far longer. */
const TAIL_CHARS = 2000;

/** The last `count` lines of a command's output, or fewer where they are very long, and how
 *  many it has in all. */
export function tailLines(
  text: string,
  count: number,
): { tail: string; lines: number; cut: boolean } {
  const whole = text.replace(/\n+$/, "");
  const lines = whole.split("\n");
  const tail = lines.slice(-count).join("\n").slice(-TAIL_CHARS);
  return { tail, lines: lines.length, cut: tail.length < whole.length };
}
