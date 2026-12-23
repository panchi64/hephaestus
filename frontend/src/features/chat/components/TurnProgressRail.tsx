import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { ACTION_TONES, Collapse, Frames, Row, StatusDot, Text } from "~/ui";
import { liveLine, waitingFor } from "../liveLine";
import type { AssistantBlock } from "../model";

/** The turn's one worded status, for as long as it runs: a hard-stepped throbber and what it
 *  is doing, or a still mark in the ask's colour while it waits on the operator. Closed by a
 *  `Collapse`, so what is below doesn't jump when the run ends. */
export function TurnProgressRail(props: {
  blocks: AssistantBlock[] | undefined;
  streaming?: boolean;
  /** Waiting behind the backend's concurrency limit, before the run's first event. */
  queued?: boolean;
  /** The model request failed and is being sent again. */
  retrying?: boolean;
}): JSX.Element {
  const asked = () => {
    const kind = waitingFor(props.blocks);
    return kind && ACTION_TONES[kind].status;
  };
  return (
    <Collapse open={Boolean(props.streaming)}>
      <Row gap={2} align="center" aria-live="polite">
        <Show
          when={!props.queued}
          fallback={
            <Text variant="label" tone="dim">
              Queued
            </Text>
          }
        >
          <Show when={asked()} fallback={<Frames class="text-info" />}>
            {(status) => <StatusDot status={status()} />}
          </Show>
          <Text variant="label" tone={asked() ?? "info"}>
            {liveLine(props.blocks, props.retrying)}
          </Text>
        </Show>
      </Row>
    </Collapse>
  );
}
