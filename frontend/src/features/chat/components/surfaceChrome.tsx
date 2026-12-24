/** Shared pieces of viewport surface bodies. Not in `~/ui`: the gutter is the pane header's. */

import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Collapse, Text, cx, type IconName } from "~/ui";
import { ProcessRow, Sep } from "./ProcessRow";

/** A ruled cell, with no fill or shadow inside the pane's own frame (design §6, §7). */
const SURFACE_CARD = "overflow-hidden border border-line";

/** `@3xl` queries the pane frame's container, not the viewport: the pane is draggable. */
const COLUMNS = "grid grid-cols-1 items-start @3xl:grid-cols-2";

const GAP = { 1: "gap-1", 1.5: "gap-1.5", 2: "gap-2" } as const;

/** A surface's scrolling body, on the pane header's gutter. */
export function SurfaceBody(props: {
  /** Space between the body's blocks. A log of one-line rows packs tighter. */
  gap?: 1 | 2;
  /** Off where the body hands scrolling to a region inside it, so a fixed header
   *  above that region stays put. */
  scroll?: boolean;
  children: JSX.Element;
}): JSX.Element {
  return (
    <div
      class={cx(
        "flex h-full min-h-0 w-full flex-col px-3 pb-2",
        GAP[props.gap ?? 2],
        props.scroll !== false && "overflow-y-auto",
      )}
    >
      {props.children}
    </div>
  );
}

/** A surface's headline figures; the line wraps and never truncates them. */
export function SurfaceSummary(props: {
  /** `center` where the line leads with a flag, whose box is taller than its text. */
  align?: "baseline" | "center";
  children: JSX.Element;
}): JSX.Element {
  return (
    <div
      class={cx(
        "flex flex-wrap gap-x-2 gap-y-1 border-b border-line pb-2",
        props.align === "center" ? "items-center" : "items-baseline",
      )}
    >
      {props.children}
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
    <div
      class={cx(
        "flex flex-col",
        gap(),
        props.ruled && "border-b border-line pb-2",
      )}
    >
      <div class="flex flex-wrap items-baseline gap-x-2 gap-y-1 pt-1">
        <Text variant="plate" tone="dim">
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
    </div>
  );
}

/** The open state stays with the caller, because callers rest differently. */
export function SurfaceCard(props: {
  open: boolean;
  onToggle: () => void;
  icon: IconName;
  iconClass?: string;
  label: string;
  /** The row's accessible name. */
  title: string;
  /** The row's one line of content, truncated beside the label. */
  detail: string;
  trailing?: JSX.Element;
  /** Whether there is anything to reveal. False keeps the toggle but holds the body
   *  shut, so a row with nothing behind it never opens onto an empty band. */
  hasBody?: boolean;
  /** Space between the body's blocks. Output-heavy bodies pack tighter. */
  gap?: 1 | 1.5;
  children: JSX.Element;
}): JSX.Element {
  return (
    <div class={SURFACE_CARD}>
      <ProcessRow
        open={props.open}
        onToggle={props.onToggle}
        icon={props.icon}
        iconClass={props.iconClass ?? "text-mark"}
        label={props.label}
        title={props.title}
        class="hover:bg-raised"
        trailing={props.trailing}
      >
        <Sep />
        <Text variant="micro" tone="default" class="min-w-0 truncate">
          {props.detail}
        </Text>
      </ProcessRow>
      <Collapse open={props.open && props.hasBody !== false}>
        <div
          class={cx(
            "flex flex-col border-t border-line px-2 py-2",
            GAP[props.gap ?? 1.5],
          )}
        >
          {props.children}
        </div>
      </Collapse>
    </div>
  );
}
