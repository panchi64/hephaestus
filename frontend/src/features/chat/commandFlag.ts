import type { Status } from "~/ui";
import { commandRunState, runStateSpec } from "~/lib/runState";
import type { HostCommandPhase } from "./model";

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
