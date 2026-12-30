import { createMemo, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  ACTION_TONES,
  Collapse,
  Frames,
  Row,
  StatusDot,
  Text,
  WorkPattern,
} from "~/ui";
import { hasSteps } from "../blocks";
import { liveLine, waitingFor } from "../liveLine";
import type { AssistantBlock } from "../model";
import { useWorkPlacement } from "../workPlacement";

/** The turn's one worded status while it runs. It goes under what the turn says, so its
 *  leaving moves nothing being read, and gives way to a lane that already says it. */
export function TurnProgressRail(props: {
  blocks: AssistantBlock[] | undefined;
  streaming?: boolean;
  /** Waiting behind the backend's concurrency limit, before the run's first event. */
  queued?: boolean;
  /** The model request failed and is being sent again. */
  retrying?: boolean;
}): JSX.Element {
  const placement = useWorkPlacement();
  const waiting = () => waitingFor(props.blocks);
  const asked = () => {
    const kind = waiting();
    return kind && ACTION_TONES[kind].status;
  };
  const line = createMemo(() => liveLine(props.blocks, props.retrying));
  const saidByLane = () =>
    placement() === "lane" &&
    hasSteps(props.blocks) &&
    !props.queued &&
    !props.retrying &&
    !waiting();
  return (
    <Show
      when={!saidByLane()}
      fallback={
        <Show when={props.streaming}>
          <span class="sr-only" aria-live="polite">
            {line().words}
          </span>
        </Show>
      }
    >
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
            <Show
              when={asked()}
              fallback={
                <Show
                  when={line().work}
                  fallback={<Frames class="text-info" />}
                >
                  {(work) => <WorkPattern kind={work()} class="text-info" />}
                </Show>
              }
            >
              {(status) => <StatusDot status={status()} />}
            </Show>
            <Text variant="label" tone={asked() ?? "info"} class="shrink-0">
              {line().words}
            </Text>
            <Show when={line().detail}>
              {(detail) => (
                <Text variant="micro" tone="dim" class="min-w-0 truncate">
                  {detail()}
                </Text>
              )}
            </Show>
          </Show>
        </Row>
      </Collapse>
    </Show>
  );
}
