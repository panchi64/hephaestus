import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Collapse, cx, DiffBar, Icon, Text } from "~/ui";
import { MODIFIED, type ChangeWord } from "../fileChanges";
import { PathLabel } from "./surfaceChrome";

/** Which files' diffs are open, by a key of the caller's. Held above the rows, since a
 *  refetch rebuilds them. */
export interface OpenFiles {
  has: (key: string) => boolean;
  toggle: (key: string) => void;
  set: (keys: Iterable<string>) => void;
}

export function createOpenFiles(): OpenFiles {
  const [open, setOpen] = createSignal<ReadonlySet<string>>(new Set());
  return {
    has: (key) => open().has(key),
    toggle: (key) =>
      setOpen((held) => {
        const next = new Set(held);
        if (!next.delete(key)) next.add(key);
        return next;
      }),
    set: (keys) => void setOpen(new Set(keys)),
  };
}

/** One changed file, and its diff under it. While the diff is read, the file's name stays at
 *  the top of the list. */
export function ChangeFileRow(props: {
  path: string;
  status: ChangeWord;
  /** Nothing of the change is left: it was put back. */
  past?: boolean;
  /** The file is gone. */
  gone?: boolean;
  /** Lines added and removed, where the backend counted them. */
  size?: { added: number; removed: number };
  /** What else to know about it, on the row's second line. */
  detail?: JSX.Element;
  /** Controls beside the row's own button, which can't hold them. */
  aside?: JSX.Element;
  open: boolean;
  onToggle: () => void;
  /** The diff, built once the row first opens. */
  children: JSX.Element;
}): JSX.Element {
  let row: HTMLDivElement | undefined;
  let head: HTMLDivElement | undefined;
  const toggle = (): void => {
    // Pinned, the name is away from the row's own top, and closing would pull the list up
    // under the pointer. Going back to the top first keeps the name where it is.
    if (
      props.open &&
      row &&
      head &&
      head.getBoundingClientRect().top > row.getBoundingClientRect().top + 1
    )
      row.scrollIntoView({ block: "start" });
    props.onToggle();
  };
  const plain = (): boolean =>
    props.status === MODIFIED && !props.past && !props.detail;
  const word = (className: string): JSX.Element => (
    <Text
      variant="micro"
      tone={props.past ? "dim" : props.status.tone}
      class={cx("shrink-0", className)}
    >
      {props.status.word}
    </Text>
  );
  return (
    <div ref={(el) => (row = el)} class="border-b border-line">
      <div
        ref={(el) => (head = el)}
        class={cx(
          "flex items-start bg-surface",
          props.open && "sticky top-0 z-20 border-b border-line",
        )}
      >
        <button
          type="button"
          onClick={toggle}
          aria-expanded={props.open ? "true" : "false"}
          class="flex min-w-0 flex-1 items-start gap-2 px-3 py-2 text-left hover:bg-raised"
        >
          <Icon
            name={props.open ? "chevron-down" : "chevron-right"}
            size={12}
            class="mt-0.5 shrink-0 text-dim"
          />
          {word("hidden w-24 @xl:block")}
          <span class="flex min-w-0 flex-1 flex-col gap-0.5">
            <span class="flex min-w-0 items-baseline gap-3">
              <PathLabel
                path={props.path}
                tone={props.past || props.gone ? "dim" : "bright"}
                struck={props.gone}
                class="flex-1"
              />
              <Show when={props.size}>
                {(size) => (
                  <DiffBar
                    figures
                    added={size().added}
                    removed={size().removed}
                  />
                )}
              </Show>
            </span>
            <span
              class={cx(
                "flex min-w-0 flex-wrap items-baseline gap-x-2",
                !props.detail && "@xl:hidden",
                // An edit is what a row in this list is, so in a narrow pane it goes unsaid
                // rather than doubling the row's height.
                plain() && "sr-only",
              )}
            >
              {word("@xl:hidden")}
              {props.detail}
            </span>
          </span>
        </button>
        <Show when={props.aside}>
          <div class="flex shrink-0 items-center py-1.5 pr-3">
            {props.aside}
          </div>
        </Show>
      </div>
      <Collapse open={props.open}>{props.children}</Collapse>
    </div>
  );
}
