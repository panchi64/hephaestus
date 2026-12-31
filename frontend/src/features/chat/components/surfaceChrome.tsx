/** Shared pieces of the side panel's views. Not in `~/ui`: the gutter is the pane bar's.
 *
 *  Layouts here query the pane's own container, since the panel is dragged: `@md` (448px)
 *  is where a row fits on one line, `@xl` (576px) where two columns do, `@4xl` (896px) wide. */

import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Collapse, Icon, Text, cx, type IconName } from "~/ui";

/** Two columns only where a list is not a sequence. */
const COLUMNS = "grid grid-cols-1 items-start @3xl:grid-cols-2";

const GAP = { 1: "gap-1", 1.5: "gap-1.5", 2: "gap-2", 4: "gap-4" } as const;

/** A view's one scroller, on the pane bar's gutter.
 *
 *  The scroller and the column are two elements on purpose: a column with a fixed height
 *  shrinks its rows to fit before it scrolls, and cuts through their text. */
export function SurfaceBody(props: {
  /** Space between the body's blocks. A log of rows packs tighter. */
  gap?: 1 | 2 | 4;
  /** No side gutter, for rows that run edge to edge and pay it themselves. */
  flush?: boolean;
  /** Names the scroller and lets the keyboard reach it, for text with no control in it. */
  label?: string;
  ref?: (el: HTMLDivElement) => void;
  children: JSX.Element;
}): JSX.Element {
  return (
    <div
      ref={(el) => props.ref?.(el)}
      role={props.label ? "region" : undefined}
      aria-label={props.label}
      tabindex={props.label ? 0 : undefined}
      class="scrollbar-thin h-full min-h-0 w-full overflow-y-auto"
    >
      <div
        class={cx(
          "flex flex-col pt-2 pb-3",
          !props.flush && "px-3",
          GAP[props.gap ?? 2],
        )}
      >
        {props.children}
      </div>
    </div>
  );
}

/** A plate heading, its count, and the rows it names. */
export function SurfaceSection(props: {
  label: string;
  count?: number;
  /** `bright` where the count is the section's headline figure rather than a tally. */
  countTone?: "dim" | "bright";
  /** More figures on the heading's line, each bringing its own `Sep`. */
  extra?: JSX.Element;
  /** One line under the heading saying what belongs here. */
  hint?: string;
  /** Rows in two columns where the pane is wide. Only for lists that are not a
   *  sequence — a log read out of order is not a log. */
  columns?: boolean;
  /** A rule under the section, where it sits above a different kind of content. */
  ruled?: boolean;
  gap?: 1 | 1.5;
  children?: JSX.Element;
}): JSX.Element {
  const gap = () => GAP[props.gap ?? 1.5];
  return (
    <section
      class={cx(
        "flex flex-col",
        gap(),
        props.ruled && "border-b border-line pb-2",
      )}
    >
      <div class="flex flex-wrap items-baseline gap-x-2 gap-y-1 pt-1">
        <Text as="h3" variant="plate" tone="dim">
          {props.label}
        </Text>
        <Show when={props.count !== undefined}>
          <Text
            variant="micro"
            tone={props.countTone ?? "dim"}
            class="tabular-nums"
          >
            {props.count}
          </Text>
        </Show>
        {props.extra}
      </div>
      <Show when={props.hint}>
        <Text variant="caption" tone="dim">
          {props.hint}
        </Text>
      </Show>
      <Show when={props.columns} fallback={props.children}>
        <div class={cx(COLUMNS, gap())}>{props.children}</div>
      </Show>
    </section>
  );
}

/** A ruled row that opens. The open state stays with the caller, because callers rest
 *  differently. Beside its headline the state and figures hold their width; in a narrow
 *  pane they go under it, so the headline is never squeezed to a few letters. */
export function SurfaceCard(props: {
  open: boolean;
  onToggle: () => void;
  icon: IconName;
  iconClass?: string;
  /** The row in full, for a pointer resting on a cut headline. */
  title: string;
  /** What the row is: the command, the page's name. */
  headline: JSX.Element;
  /** Its state and figures. */
  meta?: JSX.Element;
  /** Controls beside the row's own button, which can't hold them. */
  aside?: JSX.Element;
  /** Whether there is anything to reveal. False draws no arrow and no button. */
  hasBody?: boolean;
  /** Space between the body's blocks. */
  gap?: 1 | 1.5 | 2;
  children: JSX.Element;
}): JSX.Element {
  const opens = (): boolean => props.hasBody !== false;
  const face = (): JSX.Element => (
    <>
      <Show
        when={opens()}
        fallback={<span class="w-3 shrink-0" aria-hidden="true" />}
      >
        <Icon
          name={props.open ? "chevron-down" : "chevron-right"}
          size={12}
          class="mt-0.5 shrink-0 text-dim"
        />
      </Show>
      <Icon
        name={props.icon}
        size={12}
        class={cx("mt-0.5 shrink-0", props.iconClass ?? "text-mark")}
      />
      <span class="flex min-w-0 flex-1 flex-col gap-y-1 @md:flex-row @md:items-baseline @md:gap-x-3">
        <span class="min-w-0 flex-1">{props.headline}</span>
        <Show when={props.meta}>
          <span class="flex shrink-0 flex-wrap items-center gap-x-2 gap-y-0.5">
            {props.meta}
          </span>
        </Show>
      </span>
    </>
  );
  const ROW = "flex min-w-0 flex-1 items-start gap-2 px-2 py-1.5 text-left";
  return (
    <div class="overflow-hidden border border-line">
      <div class={cx("flex items-start", opens() && "hover:bg-raised")}>
        <Show
          when={opens()}
          fallback={
            <div class={ROW} title={props.title}>
              {face()}
            </div>
          }
        >
          <button
            type="button"
            aria-expanded={props.open ? "true" : "false"}
            title={props.title}
            onClick={() => props.onToggle()}
            class={ROW}
          >
            {face()}
          </button>
        </Show>
        {props.aside}
      </div>
      <Collapse open={props.open && opens()}>
        <div
          class={cx(
            "flex flex-col border-t border-line px-3 py-2",
            GAP[props.gap ?? 1.5],
          )}
        >
          {props.children}
        </div>
      </Collapse>
    </div>
  );
}

/** A path with its file name first. The folder gives way before the name does, and from its
 *  start, since its last part is what tells two files of one name apart. */
export function PathLabel(props: {
  path: string;
  tone?: "bright" | "default" | "dim";
  struck?: boolean;
  class?: string;
}): JSX.Element {
  const cut = (): number => props.path.lastIndexOf("/");
  const name = (): string => props.path.slice(cut() + 1);
  const folder = (): string => props.path.slice(0, Math.max(cut(), 0));
  return (
    <span
      class={cx("flex min-w-0 items-baseline gap-x-2", props.class)}
      title={props.path}
    >
      <Text
        variant="name"
        tone={props.tone ?? "bright"}
        class={cx(
          "max-w-full min-w-0 truncate",
          props.struck && "line-through",
        )}
      >
        {name()}
      </Text>
      <Show when={folder()}>
        <FolderLabel path={folder()} class="shrink-[9999]" />
      </Show>
    </span>
  );
}

/** A folder's path, cut from its start. */
export function FolderLabel(props: {
  path: string;
  class?: string;
}): JSX.Element {
  return (
    // Right-to-left puts the ellipsis at the start; the isolate keeps the path itself, and
    // a leading dot or slash, in reading order.
    <Text
      variant="micro"
      tone="dim"
      dir="rtl"
      class={cx("min-w-0 truncate text-left", props.class)}
    >
      <bdi dir="ltr">{props.path}</bdi>
    </Text>
  );
}
