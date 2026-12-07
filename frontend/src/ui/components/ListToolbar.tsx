import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../cx";
import { Text } from "../primitives/Text";
import { Icon } from "../primitives/Icon";
import { Checkbox } from "./Checkbox";
import { Input } from "./Input";
import { Select } from "./Select";

export interface ListToolbarProps {
  // search
  query: string;
  onQueryChange: (q: string) => void;
  placeholder?: string;
  // sort (omit to hide the sort control)
  sortKey?: string;
  sortOptions?: { value: string; label: string }[];
  onSortChange?: (key: string) => void;
  dir?: "asc" | "desc";
  onToggleDir?: () => void;
  // result count, e.g. "12 / 40"
  count?: number;
  total?: number;
  // select-all control (shown left of search when onToggleAll is provided)
  allSelected?: boolean;
  onToggleAll?: () => void;
  // selection / bulk-action strip (shown only while selectedCount > 0)
  selectedCount?: number;
  bulkActions?: JSX.Element;
  onClearSelection?: () => void;
  /** Extra inline filter controls placed between search and sort. */
  children?: JSX.Element;
  class?: string;
}

/**
 * The visual half of the list-scaling paradigm: a search field, an optional
 * sort control with a direction toggle, a live result count, and an optional
 * bulk-action strip. Pair with `createListView` (`~/lib/list`) for the state.
 *
 *   <ListToolbar
 *     query={view.query()} onQueryChange={view.setQuery}
 *     sortKey={view.sortKey()} sortOptions={view.sortOptions}
 *     onSortChange={view.setSort} dir={view.dir()} onToggleDir={view.toggleDir}
 *     count={view.count()} total={view.total()}
 *   />
 */
export function ListToolbar(props: ListToolbarProps): JSX.Element {
  const showCount = () =>
    props.count !== undefined && props.total !== undefined;
  const hasSort = () => (props.sortOptions?.length ?? 0) > 0;
  const selecting = () => (props.selectedCount ?? 0) > 0;

  return (
    <div class={cx("flex flex-col", props.class)}>
      <div class="flex flex-wrap items-center gap-2">
        <Show when={props.onToggleAll}>
          <Checkbox
            checked={props.allSelected}
            onChange={() => props.onToggleAll!()}
            label="All"
          />
        </Show>
        <div class="min-w-[12rem] flex-1">
          <Input
            leading="search"
            type="search"
            value={props.query}
            placeholder={props.placeholder ?? "Search…"}
            onInput={(e) => props.onQueryChange(e.currentTarget.value)}
          />
        </div>

        {props.children}

        <Show when={hasSort()}>
          <div class="flex items-center gap-1">
            <Select
              options={props.sortOptions!}
              value={props.sortKey}
              onChange={(v) => props.onSortChange?.(v)}
              class="h-8 w-auto"
            />
            <Show when={props.onToggleDir}>
              <button
                type="button"
                onClick={() => props.onToggleDir!()}
                aria-label={
                  props.dir === "asc" ? "Sort ascending" : "Sort descending"
                }
                title={props.dir === "asc" ? "Ascending" : "Descending"}
                class="flex size-8 items-center justify-center text-dim transition-colors hover:bg-raised hover:text-bright"
              >
                <Icon
                  name="chevron-down"
                  size={14}
                  class={cx(
                    "transition-transform",
                    props.dir === "asc" && "rotate-180",
                  )}
                />
              </button>
            </Show>
          </div>
        </Show>

        <Show when={showCount()}>
          <Text variant="micro" tone="dim" class="shrink-0 tabular-nums">
            {props.count} / {props.total}
          </Text>
        </Show>
      </div>

      <Show when={selecting()}>
        <div class="mt-2 flex flex-wrap items-center gap-3 border border-line bg-raised px-3 py-2">
          <Text variant="label" tone="bright" class="shrink-0">
            {props.selectedCount} SELECTED
          </Text>
          <div class="flex flex-1 flex-wrap items-center gap-2">
            {props.bulkActions}
          </div>
          <Show when={props.onClearSelection}>
            <button
              type="button"
              onClick={() => props.onClearSelection!()}
              class="flex items-center gap-1 text-dim transition-colors hover:text-bright"
            >
              <Icon name="close" size={12} />
              <Text variant="label">Clear</Text>
            </button>
          </Show>
        </div>
      </Show>
    </div>
  );
}
