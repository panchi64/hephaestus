import { createSignal, For, onSettled, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { fitTags } from "./fitTags";
import { Popover } from "./Popover";
import { Tag } from "./Tag";

/** How much of its line the list may take, so the text beside it stays readable. */
const SHARE = 0.5;
const GAP = 4;

export interface TagListProps {
  tags: string[];
  /** They sit on a selected row's fill; see `Tag`. */
  selected?: boolean;
}

/** Tags at the end of a line of text. Those that would take more than half the line sit
 *  behind a `+N`, which opens them. Its parent is the line. */
export function TagList(props: TagListProps): JSX.Element {
  let root: HTMLSpanElement | undefined;
  let ruler: HTMLSpanElement | undefined;
  const [fitting, setFitting] = createSignal(1);
  const shown = () => props.tags.slice(0, fitting());
  const hidden = () => props.tags.slice(fitting());

  onSettled(() => {
    const line = root?.parentElement;
    if (!line || !ruler) return;
    const measured = ruler;
    const observer = new ResizeObserver(() => {
      const widths = [...measured.children].map(
        (tag) => tag.getBoundingClientRect().width,
      );
      const more = widths.pop() ?? 0;
      setFitting(fitTags(widths, GAP, more, line.clientWidth * SHARE));
    });
    observer.observe(line);
    // Its size changes with the tags and with the font.
    observer.observe(measured);
    return () => observer.disconnect();
  });

  return (
    <span
      ref={(el) => {
        root = el;
      }}
      class="relative flex shrink-0 items-center gap-1"
    >
      <span
        aria-hidden="true"
        class="invisible absolute size-0 overflow-hidden"
      >
        <span
          ref={(el) => {
            ruler = el;
          }}
          class="flex w-max gap-1"
        >
          <For each={props.tags}>{(tag) => <Tag>{tag}</Tag>}</For>
          <Tag>+9</Tag>
        </span>
      </span>
      <For each={shown()}>
        {(tag) => <Tag selected={props.selected}>{tag}</Tag>}
      </For>
      <Show when={hidden().length > 0}>
        <Popover
          align="right"
          panelClass="max-w-56"
          trigger={({ open, setOpen }) => (
            <button
              type="button"
              aria-haspopup="dialog"
              aria-expanded={open() ? "true" : "false"}
              aria-label={`${hidden().length} more: ${hidden().join(", ")}`}
              onClick={() => setOpen(true)}
              // Its row can be one large button underneath, with the content set to let
              // clicks through.
              class="pointer-events-auto -m-1 flex p-1 hover:opacity-70"
            >
              <Tag selected={props.selected}>{`+${hidden().length}`}</Tag>
            </button>
          )}
          panel={() => (
            <div class="flex flex-wrap gap-1 p-2">
              <For each={hidden()}>{(tag) => <Tag>{tag}</Tag>}</For>
            </div>
          )}
        />
      </Show>
    </span>
  );
}
