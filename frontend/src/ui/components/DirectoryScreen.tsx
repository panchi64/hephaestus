import { createMemo, For, Show, type Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import { createListView, type SortDef, type SortDir } from "~/lib/list";
import type { IconName } from "../icons/registry";
import { Row } from "../primitives/Row";
import { Stack } from "../primitives/Stack";
import type { ConfirmOptions } from "./Confirm";
import { confirmThen } from "./confirmThen";
import { EmptyState } from "./EmptyState";
import { ListToolbar } from "./ListToolbar";
import { Panel } from "./Panel";
import { Resource } from "./Resource";

/** Per-row delete: a confirmation, the call, and a toast for either outcome. */
export interface DirectoryRemove<T> {
  /** The confirmation dialog for one row. */
  confirm: (item: T) => ConfirmOptions;
  run: (item: T) => Promise<unknown>;
  success: (item: T) => string;
  /** Receives the thrown error so the toast can relay the backend's reason. */
  failure: (err: unknown, item: T) => string;
}

/** What a row renderer can call besides drawing. */
export interface DirectoryRowActions<T> {
  /** Runs the `remove` flow for a row. A no-op when `remove` is not set. */
  remove: (item: T) => void;
}

export interface DirectoryEmpty {
  icon: IconName;
  message: string;
  hint?: string;
  action?: JSX.Element;
}

export interface DirectoryScreenProps<T> {
  /** The page header (a `SettingsPageHeader`). Rendered above the loading boundary so
   *  its actions stay reachable while the list loads or fails. Omit when the caller
   *  draws its own. */
  header?: JSX.Element;
  /** The async read, usually a `createMemo` over a router `query`. Read only under this
   *  screen's own Loading/Errored boundary; a refetch keeps the rendered list on screen. */
  items: Accessor<T[]>;
  /** Work to run before the boundary retries a failed read, e.g. `refreshX`. */
  onRetry?: () => void;
  /** Label of the loading affordance. */
  loadingLabel?: string;
  /** Rendered between the header and the list, given the loaded items (an
   *  `InstrumentBand`). */
  band?: (items: Accessor<T[]>) => JSX.Element;

  /** Haystack the search box matches against, per row. */
  search: (item: T) => string;
  sorts: Record<string, SortDef<T>>;
  initialSort?: string;
  initialDir?: SortDir;

  /** Wrap the list in a flush `Panel` (default). `false` lays it out bare on the page,
   *  for a list of cards. */
  framed?: boolean;
  /** The panel's plate legend. Framed only. */
  panelLabel?: string;
  /** A row above the toolbar inside the panel: tabs, a "who sees these" hint. Framed only. */
  panelHeader?: JSX.Element;
  /** Dim explainer above the toolbar, shown only while there are rows. */
  intro?: JSX.Element;
  searchPlaceholder?: string;
  /** Sits beside the toolbar (an Add button). */
  toolbarAction?: JSX.Element;
  /** The toolbar appears once there are more rows than this. Default: always. */
  toolbarThreshold?: number;

  /** No rows at all. */
  empty: DirectoryEmpty;
  /** Rows exist but the search hides them all. Falls back to `empty`'s icon and message
   *  with a generic hint. */
  noMatch?: Partial<Pick<DirectoryEmpty, "icon" | "message" | "hint">>;

  remove?: DirectoryRemove<T>;
  /** Draws one row. */
  children: (item: T, actions: DirectoryRowActions<T>) => JSX.Element;
  /** Replaces the flat list with another arrangement of the visible rows, such as
   *  headed groups. `row` draws one row exactly as `children` does. */
  list?: (items: Accessor<T[]>, row: (item: T) => JSX.Element) => JSX.Element;
  /** Dialogs and drawers the screen owns, rendered after the list. */
  dialogs?: JSX.Element;
}

/**
 * The shared skeleton of a directory screen: header, optional band, a searchable and
 * sortable list under its own Loading/Errored boundary, the two empty states (nothing
 * yet, nothing matches) and the delete confirmation. Differences between screens are
 * props and slots; a screen supplies its rows and its copy.
 *
 * `search`, `sorts`, `initialSort` and `initialDir` seed the list view when the
 * boundary resolves.
 */
export function DirectoryScreen<T>(
  props: DirectoryScreenProps<T>,
): JSX.Element {
  return (
    <Stack gap={6}>
      {props.header}
      <Resource
        data={props.items}
        onRetry={props.onRetry}
        loadingLabel={props.loadingLabel}
      >
        {(items) => directoryBody(props, items)}
      </Resource>
      {props.dialogs}
    </Stack>
  );
}

function directoryBody<T>(
  screen: DirectoryScreenProps<T>,
  items: Accessor<T[]>,
): JSX.Element {
  const view = createMemo(() =>
    createListView<T>({
      source: items,
      search: (item) => screen.search(item),
      sorts: screen.sorts,
      initialSort: screen.initialSort,
      initialDir: screen.initialDir,
    }),
  );

  const actions: DirectoryRowActions<T> = {
    remove: (item) => {
      const remove = screen.remove;
      if (remove) void removeRow(remove, item);
    },
  };
  const row = (item: T): JSX.Element => screen.children(item, actions);
  const framed = () => screen.framed !== false;
  const visible = (): T[] => view().items();

  const bar = (
    <ListToolbar
      query={view().query()}
      onQueryChange={(q) => view().setQuery(q)}
      placeholder={screen.searchPlaceholder ?? "Search…"}
      sortKey={view().sortKey()}
      sortOptions={view().sortOptions}
      onSortChange={(key) => view().setSort(key)}
      dir={view().dir()}
      onToggleDir={() => view().toggleDir()}
      count={view().count()}
      total={view().total()}
    />
  );
  const toolbar = (
    <Show when={items().length > (screen.toolbarThreshold ?? -1)}>
      <div class={framed() ? "p-3" : undefined}>
        <Show when={screen.toolbarAction} fallback={bar}>
          <Row gap={3} align="center" justify="between">
            {bar}
            {screen.toolbarAction}
          </Row>
        </Show>
      </div>
    </Show>
  );

  const rows = (
    <Show
      when={view().items().length}
      fallback={
        <Show
          when={items().length === 0 || !view().isFiltered()}
          fallback={
            <EmptyState
              icon={screen.noMatch?.icon ?? screen.empty.icon}
              message={screen.noMatch?.message ?? screen.empty.message}
              hint={screen.noMatch?.hint ?? "Nothing matches your search."}
            />
          }
        >
          <EmptyState
            icon={screen.empty.icon}
            message={screen.empty.message}
            hint={screen.empty.hint}
            action={screen.empty.action}
          />
        </Show>
      }
    >
      <Show
        when={screen.list}
        fallback={<For each={view().items()}>{(item) => row(item)}</For>}
      >
        {screen.list?.(visible, row)}
      </Show>
    </Show>
  );

  const intro = (
    <Show when={items().length > 0 && screen.intro}>{screen.intro}</Show>
  );

  return (
    <>
      {screen.band?.(items)}
      <Show
        when={framed()}
        fallback={
          <Stack gap={4}>
            {intro}
            {toolbar}
            {rows}
          </Stack>
        }
      >
        <Panel flush label={screen.panelLabel}>
          {screen.panelHeader}
          <Show when={items().length > 0 && screen.intro}>
            <div class="px-3 pt-3">{screen.intro}</div>
          </Show>
          {toolbar}
          {rows}
        </Panel>
      </Show>
    </>
  );
}

function removeRow<T>(remove: DirectoryRemove<T>, item: T): Promise<boolean> {
  return confirmThen({
    ...remove.confirm(item),
    run: () => remove.run(item),
    success: remove.success(item),
    failure: (err) => remove.failure(err, item),
  });
}
