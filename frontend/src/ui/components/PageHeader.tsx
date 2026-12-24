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

/** A header's readouts, split by hairlines. A numeric zero is left out. */
export function HeaderReadouts(props: {
  items: HeaderReadout[];
  class?: string;
}): JSX.Element {
  const shown = () => props.items.filter((item) => item.value !== 0);
  return (
    <Show when={shown().length}>
      <dl class={cx("flex min-w-0 items-center", props.class)}>
        <For each={shown()}>
          {(item) => (
            <div class="flex min-w-0 items-baseline gap-2 border-line-strong px-3 max-md:not-first:border-l md:border-l">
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
      data-strip=""
      class={cx(
        "flex shrink-0 flex-wrap items-center gap-x-4 border-b border-line-strong px-6",
        props.class,
      )}
    >
      {/* The first line is the strip, less its rule; readouts drop below it when narrow. */}
      <div class="flex h-[calc(var(--strip-h)-1px)] min-w-0 items-center gap-4">
        <Text as="h1" variant="title" tone="bright" class="truncate">
          {props.title}
        </Text>
        {status()}
      </div>
      <HeaderReadouts
        items={props.readouts ?? []}
        class="max-md:order-last max-md:-ml-3 max-md:basis-full max-md:pb-3"
      />
      <Show when={actions()}>
        <div class="ml-auto flex items-center gap-2">{actions()}</div>
      </Show>
    </header>
  );
}
