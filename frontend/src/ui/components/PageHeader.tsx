import { children, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text, type TextTone } from "../primitives/Text";

/** A fact the page can't show better below: a dim legend and its value. */
export interface HeaderReadout {
  label: string;
  value: JSX.Element;
  tone?: TextTone;
}

/** A header's readouts, split by hairlines. The caller leaves out a figure that is zero. */
export function HeaderReadouts(props: { items: HeaderReadout[] }): JSX.Element {
  return (
    <Show when={props.items.length}>
      <dl class="flex min-w-0 items-center">
        <For each={props.items}>
          {(item) => (
            <div class="flex min-w-0 items-baseline gap-2 border-l border-line-strong px-3">
              <Text as="dt" variant="plate" tone="dim" class="shrink-0">
                {item.label}
              </Text>
              <Text
                as="dd"
                variant="label"
                tone={item.tone ?? "bright"}
                class="truncate"
              >
                {item.value}
              </Text>
            </div>
          )}
        </For>
      </dl>
    </Show>
  );
}

export interface PageHeaderProps {
  title: string;
  readouts?: HeaderReadout[];
  /** Read-only state beside the title. */
  status?: JSX.Element;
  /** Buttons at the right. */
  actions?: JSX.Element;
  class?: string;
}

/** A page's top strip. Its height is every column's (`--strip-h`), so the rules under
 *  them meet; when it wraps, the first line keeps that height. */
export function PageHeader(props: PageHeaderProps): JSX.Element {
  // Resolved once: reading a slot prop twice builds it twice.
  const status = children(() => props.status);
  const actions = children(() => props.actions);
  return (
    <header
      class={cx(
        "flex min-h-strip shrink-0 flex-wrap items-center gap-x-4 gap-y-1 border-b border-line-strong px-6 py-1",
        props.class,
      )}
    >
      <Text as="h1" variant="title" tone="bright" class="truncate">
        {props.title}
      </Text>
      {status()}
      <HeaderReadouts items={props.readouts ?? []} />
      <Show when={actions()}>
        <div class="ml-auto flex items-center gap-2">{actions()}</div>
      </Show>
    </header>
  );
}
