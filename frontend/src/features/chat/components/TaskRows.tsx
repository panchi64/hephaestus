import { createMemo, createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { CodeSpanText, cx, Frames, Icon, Text, type TextTone } from "~/ui";
import type { TaskItem } from "~/lib/stream";
import { taskLabel } from "../taskItems";

/** Rows in the folded list. */
const WINDOW = 5;

/** Fill against border carries the state in shape, so hue isn't the only signal. A running
 *  task has no square: it gets `Frames`. */
const SQUARE: Record<Exclude<TaskItem["status"], "in_progress">, string> = {
  completed: "bg-nominal",
  pending: "border border-mark",
  cancelled: "border border-line",
  blocked: "border border-alert",
};

const TONE: Record<TaskItem["status"], TextTone> = {
  completed: "default",
  in_progress: "bright",
  pending: "default",
  cancelled: "dim",
  blocked: "default",
};

/** The states a row shows only by its mark, as a screen reader says them. */
const SPOKEN: Partial<Record<TaskItem["status"], string>> = {
  completed: "Done:",
  in_progress: "Running:",
  pending: "To do:",
};

/** The states a row also names in words. */
const WORD: Partial<
  Record<TaskItem["status"], { word: string; tone: TextTone }>
> = {
  blocked: { word: "Blocked", tone: "alert" },
  cancelled: { word: "Cancelled", tone: "dim" },
};

/** The agent's task list as rows, read-only: an edit here would disagree with what the model
 *  reads back. Folded to a few rows around the running or next task. */
export function TaskRows(props: {
  items: () => TaskItem[];
  /** Every row, and no side padding, for a list in a scroller that has its own gutter. */
  all?: boolean;
}): JSX.Element {
  const [expanded, setExpanded] = createSignal(false);

  const items = () => props.items();

  // The running task, else the next pending one, else the end of a finished list.
  const frontier = createMemo(() => {
    const list = items();
    if (list.length === 0) return -1;
    const running = list.findIndex((i) => i.status === "in_progress");
    if (running !== -1) return running;
    const next = list.findIndex((i) => i.status === "pending");
    if (next !== -1) return next;
    return list.length - 1;
  });

  const visible = createMemo(() => {
    const list = items();
    if (props.all || expanded())
      return list.map((item, index) => ({ item, index }));
    const start = Math.max(0, frontier() - 2);
    return list
      .slice(start, start + WINDOW)
      .map((item, i) => ({ item, index: start + i }));
  });

  const hidden = createMemo(() => items().length - visible().length);
  const gutter = () => !props.all && "px-3";

  return (
    <Show when={items().length > 0}>
      <div class={cx(!props.all && "py-1")}>
        <ol>
          <For each={visible()}>
            {({ item, index }) => (
              <li
                class={cx("relative flex items-start gap-2 py-1", gutter())}
                data-state={item.status}
                aria-current={
                  index === frontier() &&
                  (item.status === "in_progress" || item.status === "pending")
                    ? "step"
                    : undefined
                }
              >
                <Show
                  when={item.status === "in_progress"}
                  fallback={
                    <span
                      class={cx(
                        "mt-1 size-3 shrink-0",
                        SQUARE[item.status as keyof typeof SQUARE],
                      )}
                      aria-hidden="true"
                    />
                  }
                >
                  {/* The square's own box, so a task changing state moves no text. */}
                  <Frames class="mt-1 size-3 shrink-0 text-center leading-3 text-info" />
                </Show>
                <Show when={SPOKEN[item.status]}>
                  {(spoken) => <span class="sr-only">{spoken()}</span>}
                </Show>
                <CodeSpanText
                  variant="body"
                  tone={TONE[item.status]}
                  class={cx(
                    "min-w-0 flex-1 break-words [&_code]:text-inherit",
                    item.status === "cancelled" && "line-through",
                  )}
                >
                  {taskLabel(item)}
                </CodeSpanText>
                <Show when={WORD[item.status]}>
                  {(state) => (
                    <Text
                      variant="meta"
                      tone={state().tone}
                      class="mt-0.5 shrink-0"
                    >
                      {state().word}
                    </Text>
                  )}
                </Show>
              </li>
            )}
          </For>
        </ol>
        <Show when={hidden() > 0}>
          <button
            type="button"
            class={cx(
              "flex w-full items-center gap-2 py-1 text-left",
              gutter(),
            )}
            aria-expanded={expanded() ? "true" : "false"}
            onClick={() => setExpanded((v) => !v)}
          >
            <Icon
              name={expanded() ? "chevron-up" : "chevron-down"}
              size={12}
              class="text-dim"
            />
            <Text variant="label" tone="dim">
              {expanded() ? "Collapse" : `+${hidden()} more`}
            </Text>
          </button>
        </Show>
      </div>
    </Show>
  );
}
