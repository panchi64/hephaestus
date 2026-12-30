import { createEffect, createSignal } from "solid-js";

/** What the operator chose about the work their message waits behind. */
export type QueueChoice = "open" | "pausing" | "waiting";

export interface QueueChoiceState {
  choice: () => QueueChoice;
  pause: () => Promise<void>;
  keepWaiting: () => void;
}

/** The choice over one wait. A pause that was made opens it again if other work then
 *  stands in the way, which `canPause` coming back says. */
export function createQueueChoice(
  canPause: () => boolean,
  /** Ask for the pause; false when it couldn't be had. */
  askForPause: () => Promise<boolean>,
): QueueChoiceState {
  const [choice, setChoice] = createSignal<QueueChoice>("open");
  createEffect(canPause, (can, could) => {
    if (can && could === false)
      setChoice((now) => (now === "pausing" ? "open" : now));
  });
  return {
    choice,
    pause: async () => {
      setChoice("pausing");
      if (!(await askForPause())) setChoice("open");
    },
    keepWaiting: () => setChoice("waiting"),
  };
}
