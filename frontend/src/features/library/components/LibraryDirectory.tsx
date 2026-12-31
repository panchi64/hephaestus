import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import type { SortDef, SortDir } from "~/lib/list";
import { useTabParam } from "~/lib/useTabParam";
import type { SectionId } from "~/app/settings-dialog/sections";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import {
  Button,
  DirectoryScreen,
  HIDDEN_FILE_INPUT,
  InfoHint,
  Icon,
  ListRow,
  Menu,
  Row,
  Tabs,
  Text,
  Tooltip,
  useFileDrop,
  type HeaderReadout,
  type IconName,
  type MenuItem,
} from "~/ui";
import {
  filterByTab,
  LIBRARY_TABS,
  LIBRARY_TAB_VALUES,
  searchText,
  type LibraryEntry,
  type LibraryGroup,
  type LibraryTab,
} from "../model";

export interface LibraryDirectoryProps<T extends LibraryEntry> {
  /** The settings section this directory is the pane of; it titles the header. */
  section: SectionId;
  /** Singular and plural nouns for the empty states and the New button. */
  noun: string;
  nouns: string;
  icon: IconName;
  items: T[];
  /** Revalidates the read behind `items` before Retry. */
  onRetry: () => void;
  sorts: Record<string, SortDef<T>>;
  initialSort: string;
  initialDir: SortDir;
  readouts?: HeaderReadout[];
  /** Text of the info hint beside the tabs. */
  draftHint: string;
  /** What Import accepts, shown on the button's tooltip. */
  importHint: string;
  importAccept: string;
  importing: boolean;
  onImport: (file: File | undefined) => void;
  /** Absent where items are not created by hand; the New button is omitted. */
  onNew?: () => void;
  onOpen: (item: T) => void;
  /** A row's label, when it is not the item's name. Search matches it instead of the
   *  name; a `sorts` entry by name should compare it too. */
  rowLabel?: (item: T) => string;
  /** Puts each item's description on a line under its label. */
  describeRows?: boolean;
  /** Everything on the right of a row except the `…` menu. */
  rowRight: (item: T) => JSX.Element;
  menuItems: (item: T) => MenuItem[];
  /** Splits the searched, sorted rows into headed sections; without it the list is flat. */
  groups?: (visible: T[]) => LibraryGroup<T>[];
  /** Hint shown under an empty unfiltered list. */
  emptyCreateHint: string;
  /** The create dialog, rendered once beside the list. */
  children?: JSX.Element;
}

/** The directory Skills, Agents and Plugins share: Import / New, counted All / Published /
 *  Draft tabs, search and sort, and a row list, flat or grouped. */
export function LibraryDirectory<T extends LibraryEntry>(
  props: LibraryDirectoryProps<T>,
): JSX.Element {
  const [tab, setTab] = useTabParam<LibraryTab>(
    "tab",
    LIBRARY_TAB_VALUES,
    "all",
  );
  const picker = useFileDrop((files) => props.onImport(files[0]));

  const label = (item: T): string => props.rowLabel?.(item) ?? item.name;

  const emptyHint = (): string => {
    if (tab() === "all") return props.emptyCreateHint;
    return tab() === "published"
      ? "Publish a draft to see it here."
      : `There are no drafts. ${props.onNew ? "New and imported" : "Imported"} ${props.nouns} start as one.`;
  };

  return (
    <DirectoryScreen
      header={
        <SettingsPageHeader
          section={props.section}
          readouts={props.readouts}
          actions={
            <Row gap={2}>
              <input
                ref={picker.bindInput}
                {...HIDDEN_FILE_INPUT}
                multiple={false}
                accept={props.importAccept}
                {...picker.inputHandlers}
              />
              <Tooltip label={props.importHint} side="bottom">
                <Button
                  variant="default"
                  leading="upload"
                  disabled={props.importing}
                  onClick={picker.openPicker}
                >
                  {props.importing ? "Importing…" : "Import"}
                </Button>
              </Tooltip>
              <Show when={props.onNew}>
                {(onNew) => (
                  <Button variant="primary" leading="plus" onClick={onNew()}>
                    New {props.noun}
                  </Button>
                )}
              </Show>
            </Row>
          }
        />
      }
      items={() => filterByTab(props.items, tab())}
      onRetry={props.onRetry}
      panelHeader={
        <div class="flex items-center justify-between gap-3 border-b border-line pr-3">
          <Tabs
            items={LIBRARY_TABS.map((t) => ({
              value: t.value,
              label: `${t.label} ${filterByTab(props.items, t.value).length}`,
            }))}
            value={tab()}
            onChange={(v) => setTab(v as LibraryTab)}
          />
          <Row align="center" gap={3}>
            <Row align="center" gap={1}>
              <Text variant="micro" tone="dim">
                Draft
              </Text>
              <InfoHint label={props.draftHint} />
            </Row>
          </Row>
        </div>
      }
      searchPlaceholder="Search by name or description…"
      search={(item) =>
        searchText({ name: label(item), description: item.description })
      }
      sorts={props.sorts}
      initialSort={props.initialSort}
      initialDir={props.initialDir}
      empty={{
        icon: props.icon,
        message:
          tab() === "all"
            ? `No ${props.nouns}`
            : `No ${tab() === "published" ? "published" : "draft"} ${props.nouns}`,
        hint: emptyHint(),
      }}
      noMatch={{ hint: `No ${props.nouns} match your search.` }}
      list={(items, row) => (
        <Show
          when={props.groups}
          fallback={<For each={items()}>{(item) => row(item)}</For>}
        >
          {(groups) => (
            <For each={groups()(items())} keyed={false}>
              {(group) => (
                <section>
                  <div class="flex items-baseline gap-3 px-3 pt-4 pb-1">
                    <Text variant="plate">{group().label}</Text>
                    <Text variant="caption" tone="dim" class="truncate">
                      {group().note}
                    </Text>
                  </div>
                  <For each={group().items}>{(item) => row(item)}</For>
                </section>
              )}
            </For>
          )}
        </Show>
      )}
      dialogs={props.children}
    >
      {(item) => (
        <ListRow
          label={label(item)}
          description={props.describeRows ? item.description : undefined}
          leading={props.icon}
          onClick={() => props.onOpen(item)}
          right={
            <span class="flex shrink-0 items-center gap-3">
              {props.rowRight(item)}
              {/* Stop row navigation when interacting with the menu. */}
              <span
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                }}
              >
                <Menu
                  trigger={
                    <span class="px-1 text-dim hover:text-bright">
                      <Icon name="more" size={14} />
                    </span>
                  }
                  items={props.menuItems(item)}
                />
              </span>
            </span>
          }
        />
      )}
    </DirectoryScreen>
  );
}
