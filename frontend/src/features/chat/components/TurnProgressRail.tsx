import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Collapse, Frames, Row, Text } from "~/ui";
import { liveLine } from "../liveLine";
import type { AssistantBlock } from "../model";

/** The turn's one worded status, for as long as it runs: a hard-stepped throbber and what it
 *  is doing. Closed by a `Collapse`, so what is below doesn't jump when the run ends. */
export function TurnProgressRail(props: {
  blocks: AssistantBlock[] | undefined;
  streaming?: boolean;
  /** Waiting behind the backend's concurrency limit, before the run's first event. */
  queued?: boolean;
  /** The model request failed and is being sent again. */
  retrying?: boolean;
}): JSX.Element {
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
          <Frames class="text-info" />
          <Text variant="label" tone="info">
            {liveLine(props.blocks, props.retrying)}
          </Text>
        </Show>
      </Row>
    </Collapse>
  );
}
