import { createMemo, createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";
import { Tip } from "./Tooltip";

/** `passed` is a failure or a stop that later items got past; `failed` still stands. */
export type TickState = "done" | "live" | "todo" | "passed" | "failed";

export interface Tick {
  state: TickState;
  /** Names the item in a tip. */
  label: string;
  /** Sets it apart from the one before it. */
  gap?: true;
}

export interface TickStripProps {
  /** Oldest first. */
  ticks: Tick[];
  /** `bar` for a run of steps, `square` for a list of things. */
  shape?: "bar" | "square";
  /** Bars stacked downward. Every one is drawn, so the caller keeps them to its height. */
  vertical?: boolean;
  /** What the strip shows, in words. */
  "aria-label": string;
  class?: string;
}

const MARK: Record<TickState, string> = {
  done: "bg-mark",
  live: "bg-info heph-pulse",
  todo: "border border-line-strong",
  passed: "border border-mark",
  failed: "bg-alert",
};

/** The most marks drawn; earlier ones are counted instead. */
const LIMIT = 24;

/** One mark per item, coloured only where something is live or wrong. Pointing at a mark
 *  names it; the whole strip has one spoken summary and takes no tab stop. */
export function TickStrip(props: TickStripProps): JSX.Element {
  const [at, setAt] = createSignal<{ el: HTMLElement; index: number } | null>(
    null,
  );
  const hidden = createMemo(() =>
    props.vertical ? 0 : Math.max(0, props.ticks.length - LIMIT),
  );
  const box = (): string =>
    props.vertical
      ? "h-1 w-2.5"
      : props.shape === "square"
        ? "size-2"
        : "h-2.5 w-1";
  const label = (): string | undefined => {
    const spot = at();
    return spot ? props.ticks[spot.index]?.label : undefined;
  };
  const point = (e: PointerEvent): void => {
    const el = e.target;
    setAt(
      el instanceof HTMLElement && el.dataset.tick
        ? { el, index: Number(el.dataset.tick) }
        : null,
    );
  };
  return (
    <span
      role="img"
      aria-label={props["aria-label"]}
      class={cx(
        "inline-flex shrink-0 items-center gap-0.5",
        props.vertical && "flex-col",
        props.class,
      )}
      onPointerOver={point}
      onPointerLeave={() => setAt(null)}
      onPointerDown={() => setAt(null)}
    >
      <Show when={hidden() > 0}>
        <Text variant="micro" tone="dim" class="mr-1 tabular-nums">
          +{hidden()}
        </Text>
      </Show>
      {/* By position: a list grows at its end, and its items are built afresh each time. */}
      <For each={props.ticks.slice(hidden())} keyed={false}>
        {(tick, i) => (
          <span
            data-tick={hidden() + i}
            class={cx(
              "shrink-0",
              box(),
              tick().gap && (props.vertical ? "mt-1.5" : "ml-1"),
              MARK[tick().state],
            )}
          />
        )}
      </For>
      <Show when={label() ? at()?.el : undefined} keyed>
        {(el: HTMLElement) => <Tip anchor={() => el} label={label() ?? ""} />}
      </Show>
    </span>
  );
}
