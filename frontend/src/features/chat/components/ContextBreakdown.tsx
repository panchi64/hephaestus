import { For, Show, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import { compactCount, exactCount, pct } from "~/lib/format";
import { Icon, Text } from "~/ui";
import type { ContextUsage, LastRequest } from "../model";
import {
  contextRows,
  foldMarker,
  type ContextDetail,
  type ContextRow,
  type FoldMarker,
} from "./contextRows";
import { LastRequestPanel } from "./LastRequestPanel";
import { StackedBar } from "./StackedBar";

/** The ring's severity tones, except `bright` at rest: an opened panel needn't recede. */
const HEADLINE_TONE = {
  nominal: "bright",
  warn: "warn",
  alert: "alert",
} as const;

/** The backend emits a segment only once it weighs something, so a row that didn't arrive
 *  gets no placeholder. */
export function ContextBreakdown(props: {
  usage: ContextUsage;
  /** Per request, unlike the composer line's cumulative figures. */
  lastRequest?: LastRequest | null;
}): JSX.Element {
  const rows = () => contextRows(props.usage);
  const fold = () => foldMarker(props.usage);
  const percent = () => props.usage.fraction * 100;
  return (
    <>
      <div class="flex items-baseline justify-between gap-3">
        <div class="flex items-baseline gap-2">
          <Text
            variant="readout"
            tone={HEADLINE_TONE[props.usage.level]}
            class="tabular-nums"
          >
            {pct(percent())}
          </Text>
          <Text variant="plate" tone="dim">
            of context used
          </Text>
        </div>
        <Text variant="micro" tone="dim">
          ~{compactCount(props.usage.used, true)} /{" "}
          {compactCount(props.usage.window, true)}
        </Text>
      </div>

      <Bar rows={rows()} fold={fold()} />

      <Show when={fold()}>
        {(mark) => (
          <Text variant="caption" tone="dim">
            <Show
              when={mark().active}
              fallback={`Auto-compaction is off for this thread. It would compact at ${pct(mark().pct)}.`}
            >
              <Show
                when={!mark().passed}
                fallback={`Past ${pct(mark().pct)}, so the next turn compacts this thread.`}
              >
                Compacts at {pct(mark().pct)}, about{" "}
                {compactCount(mark().headroomTokens, true)} tokens from here.
              </Show>
            </Show>
          </Text>
        )}
      </Show>

      <div class="flex flex-col">
        <For each={rows()}>{(row) => <Row row={row} />}</For>
      </div>

      <Show when={!props.usage.parts}>
        <Text variant="caption" tone="dim">
          The breakdown appears once a turn has run — the tool schemas and
          system prompt aren't in the stored transcript, so they're measured as
          a message is sent, then kept with the thread.
        </Text>
      </Show>

      <Text variant="micro" tone="dim">
        {exactCount(props.usage.used)} of {exactCount(props.usage.window)}{" "}
        tokens
      </Text>

      <Show when={props.lastRequest}>
        {(request) => <LastRequestPanel request={request()} />}
      </Show>
    </>
  );
}

/** Rows are shares of the whole window, not of what is used, so the bar agrees with the ring. */
function Bar(props: {
  rows: ContextRow[];
  /** Where this thread folds, when the backend reported a policy. */
  fold: FoldMarker | null;
}): JSX.Element {
  return (
    <div class="relative w-full">
      <StackedBar
        segments={props.rows.map((row) => ({
          key: row.key,
          share: row.share,
          fill: row.fill,
        }))}
      />
      <Show when={props.fold}>
        {(mark) => (
          // Taller than the bar so it shows over fill and free tail alike.
          // Luminance marks active or paused, since hue means severity here.
          <div
            aria-hidden="true"
            class={[
              "absolute -top-0.5 h-2 w-px -translate-x-1/2",
              mark().active ? "bg-bright" : "bg-mark",
            ]}
            style={{ left: `${mark().pct}%` }}
          />
        )}
      </Show>
    </div>
  );
}

function Row(props: { row: ContextRow }): JSX.Element {
  const [open, setOpen] = createSignal(false);
  const expandable = () => props.row.detail.length > 0;
  return (
    <div>
      <button
        type="button"
        disabled={!expandable()}
        aria-expanded={expandable() ? (open() ? "true" : "false") : undefined}
        onClick={() => setOpen(!open())}
        class="group flex w-full items-center gap-2 py-1 text-left enabled:cursor-pointer"
      >
        {/* Square: at 8px the control radius turns a swatch into a blob. */}
        <span class="flex size-3 shrink-0 items-center justify-center">
          <Show
            when={expandable()}
            fallback={<span class={`size-2 ${props.row.fill}`} />}
          >
            <Icon
              name={open() ? "chevron-down" : "chevron-right"}
              size={12}
              class="text-dim group-hover:text-bright"
            />
          </Show>
        </span>
        <Show when={expandable()}>
          <span class={`size-2 shrink-0 ${props.row.fill}`} />
        </Show>
        <Text variant="label" tone="default" class="min-w-0 truncate">
          {props.row.label}
        </Text>
        <span class="ml-auto flex shrink-0 items-baseline gap-3">
          <Text variant="micro" tone="dim" class="tabular-nums">
            ~{compactCount(props.row.tokens, true)}
          </Text>
          <Text variant="micro" tone="dim" class="w-11 text-right tabular-nums">
            {pct(props.row.share, 1)}
          </Text>
        </span>
      </button>

      <Show when={open()}>
        <div class="mb-1 ml-5 flex flex-col border-l border-line pl-3">
          <For each={props.row.detail}>{(item) => <Detail item={item} />}</For>
        </div>
      </Show>
    </div>
  );
}

function Detail(props: { item: ContextDetail }): JSX.Element {
  return (
    <div class="flex items-baseline gap-3 py-1">
      <Text variant="micro" tone="dim" class="min-w-0 truncate">
        {props.item.label}
      </Text>
      <span class="ml-auto flex shrink-0 items-baseline gap-3">
        <Show when={props.item.count !== null}>
          <Text variant="micro" tone="dim" class="tabular-nums">
            {props.item.count} tools
          </Text>
        </Show>
        <Text variant="micro" tone="default" class="tabular-nums">
          ~{compactCount(props.item.tokens, true)}
        </Text>
        {/* Stands in for the group row's share column, so token figures line up. */}
        <span class="w-11" aria-hidden="true" />
      </span>
    </div>
  );
}
