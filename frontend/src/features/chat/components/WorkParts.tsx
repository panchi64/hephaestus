/** Pieces the lane, the strip and the panel share. */

import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { CodeSpanText, Text } from "~/ui";
import type { BlockGroup } from "../blocks";
import { withoutStrong } from "../markdownPreview";
import type { TextBlock } from "../model";
import { workTicksLabel, type WorkTick } from "../workShape";

/** A remark at the log's size. Its emphasis marks are dropped, since the log has one weight. */
export function WorkNote(props: {
  group: BlockGroup;
  class?: string;
}): JSX.Element {
  const said = () =>
    withoutStrong((props.group.blocks[0] as TextBlock).text.trim());
  return (
    <CodeSpanText variant="caption" tone="dim" class={props.class}>
      {said()}
    </CodeSpanText>
  );
}

export function WorkCount(props: { ticks: WorkTick[] }): JSX.Element {
  return (
    <Text variant="micro" tone="dim" class="shrink-0 tabular-nums">
      {workTicksLabel(props.ticks).replace(", ", " · ")}
    </Text>
  );
}

export function TraceButton(props: { onTrace?: () => void }): JSX.Element {
  return (
    <Show when={props.onTrace}>
      {(open) => (
        <button
          type="button"
          aria-label="Open this turn's call trace"
          class="ml-auto shrink-0"
          onClick={() => open()()}
        >
          <Text variant="micro" tone="dim" class="hover:text-bright">
            Trace
          </Text>
        </button>
      )}
    </Show>
  );
}
