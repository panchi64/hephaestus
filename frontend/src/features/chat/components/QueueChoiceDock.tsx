import { Show, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Row, Text } from "~/ui";
import type { RunQueue } from "../stream/fold";

/**
 * A message waiting behind unattended work, and the choice to pause that work.
 *
 * Waiting is what happens without an answer, so it is a quiet row and not the action tier:
 * nothing is blocked on the operator. Mounted for one wait, so an answer lasts that long.
 */
export function QueueChoiceDock(props: {
  queue: RunQueue;
  /** Ask for the pause; false when it couldn't be had. */
  onPause: () => Promise<boolean>;
}): JSX.Element {
  const [choice, setChoice] = createSignal<"open" | "pausing" | "waiting">(
    "open",
  );
  const pause = async (): Promise<void> => {
    setChoice("pausing");
    if (!(await props.onPause())) setChoice("open");
  };
  const pausing = () => choice() === "pausing";
  return (
    <Show when={pausing() || (choice() === "open" && props.queue.canPause)}>
      <Row
        justify="between"
        align="center"
        gap={3}
        class="mb-2 flex-wrap border border-line px-3 py-2"
      >
        <Text variant="body" tone="dim" role="status" class="min-w-0 flex-1">
          {pausing()
            ? "Pausing after its current step. It carries on once your turn is done."
            : `Waiting for ${props.queue.endpoint}. A sub-agent or routine is using it.`}
        </Text>
        <Show when={!pausing()}>
          <Row gap={2} align="center" class="shrink-0">
            <Button size="sm" variant="default" onClick={() => void pause()}>
              Pause it
            </Button>
            <Button
              size="sm"
              variant="ghost"
              onClick={() => setChoice("waiting")}
            >
              Keep waiting
            </Button>
          </Row>
        </Show>
      </Row>
    </Show>
  );
}
