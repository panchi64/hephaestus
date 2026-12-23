import { For, Show, createEffect } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Icon, Text, cx } from "~/ui";
import type { ViewItem } from "../viewport/viewItems";
import {
  classifyViewItem,
  viewItemTimeLabel,
  viewItemVersionLabel,
} from "./ViewChip";

/** A scrubber over the conversation's View items. Clicking the latest cell clears the pin, as
 *  the version dropdown does. */
export function ViewTimelineRail(props: {
  items: ViewItem[];
  /** The item actually shown (pinned, or the latest when following). */
  selectedKey: string | null;
  /** True when nothing is pinned (following the latest as new versions arrive). */
  followingLatest: boolean;
  onSelect: (key: string) => void;
}): JSX.Element {
  const cellRefs = new Map<string, HTMLButtonElement>();

  // Keep the active cell in view whenever the followed/pinned item changes —
  // including when a new version arrives while following latest.
  createEffect(
    () => props.selectedKey,
    (key) => {
      if (!key) return;
      cellRefs.get(key)?.scrollIntoView({ block: "nearest" });
    },
  );

  return (
    <Show when={props.items.length >= 2}>
      <div
        role="listbox"
        aria-label="Version timeline"
        class="scrollbar-thin flex shrink-0 items-stretch overflow-x-auto bg-surface"
      >
        <For each={props.items}>
          {(item) => {
            const active = () => item.key === props.selectedKey;
            const cls = classifyViewItem(item);
            const time = viewItemTimeLabel(item);
            const version = viewItemVersionLabel(item);
            return (
              <button
                type="button"
                ref={(el) => cellRefs.set(item.key, el)}
                onClick={() => props.onSelect(item.key)}
                role="option"
                aria-selected={active() ? "true" : "false"}
                class={cx(
                  "flex shrink-0 flex-col items-start gap-0.5 border-r border-line px-3 py-1.5 text-left transition-colors",
                  active() ? "bg-raised" : "hover:bg-raised",
                )}
              >
                <span class="flex items-center gap-1">
                  <Icon
                    name={cls.icon}
                    size={11}
                    class={active() ? "text-bright" : "text-dim"}
                  />
                  <Text variant="micro" tone={active() ? "bright" : "dim"}>
                    {cls.word}
                  </Text>
                  <Show when={item.keeper}>
                    <Icon
                      name="pin"
                      size={10}
                      class={active() ? "text-bright" : "text-dim"}
                    />
                  </Show>
                </span>
                <span class="flex items-center gap-1">
                  <Show when={version}>
                    <Text variant="micro" tone={active() ? "bright" : "dim"}>
                      {version}
                    </Text>
                  </Show>
                  <Show when={time}>
                    <Text variant="micro" tone="dim">
                      {time}
                    </Text>
                  </Show>
                  <Show when={item.isLatest && props.followingLatest}>
                    <Text variant="meta" tone="dim">
                      Latest
                    </Text>
                  </Show>
                </span>
              </button>
            );
          }}
        </For>
      </div>
    </Show>
  );
}
