import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { cx } from "../../cx";
import { Icon } from "../../primitives/Icon";
import { Text } from "../../primitives/Text";
import { Menu, type MenuItem } from "../Menu";
import { StatusCell } from "../StatusBar";
import { Tooltip } from "../Tooltip";
import type { ComposerFolder, ComposerFoldersApi } from "./types";

/** Gives the thread a folder of the operator's computer. With `folds`, a narrow strip leaves
 *  it to the copy in the `more` menu. */
export function FolderButton(props: {
  folders: ComposerFoldersApi | undefined;
  disabled: boolean;
  folds: boolean;
}): JSX.Element {
  return (
    <Show when={props.folders}>
      {(folders) => (
        <Tooltip
          label="Add a folder"
          side="top"
          delay={600}
          class={cx(
            "shrink-0",
            props.folds && "@max-composer-narrow/composer:hidden",
          )}
        >
          <StatusCell
            aria-label="Add a folder"
            disabled={props.disabled}
            onClick={() => folders().add()}
            class="px-3"
          >
            <Icon name="folder" size={14} />
          </StatusCell>
        </Tooltip>
      )}
    </Show>
  );
}

/** The folder button as a row of the `more` menu. The menu is drawn outside the composer, so
 *  only the copy mounted in the strip matches the query that hides it. */
export function FolderMenuCell(props: {
  folders: ComposerFoldersApi | undefined;
  disabled: boolean;
}): JSX.Element {
  return (
    <Show when={props.folders}>
      {(folders) => (
        <StatusCell
          disabled={props.disabled}
          onClick={() => folders().add()}
          class="@min-[0px]/composer:hidden"
        >
          <Icon name="folder" size={12} />
          add a folder
        </StatusCell>
      )}
    </Show>
  );
}

function FolderChip(props: {
  folder: ComposerFolder;
  api: ComposerFoldersApi;
}): JSX.Element {
  const access = () => (props.folder.writable ? "can edit" : "read only");
  const items = (): MenuItem[] => {
    const stops = props.api.stops();
    return [
      props.folder.writable
        ? {
            label: stops ? "Stop and make read only" : "Make read only",
            icon: "lock",
            onSelect: () => props.api.setWritable(props.folder, false),
          }
        : {
            label: "Allow editing",
            icon: "pen",
            onSelect: () => props.api.setWritable(props.folder, true),
          },
      {
        label: stops ? "Stop and remove" : "Remove",
        icon: "close",
        danger: true,
        separated: true,
        onSelect: () => props.api.remove(props.folder),
      },
    ];
  };
  return (
    <Menu
      align="left"
      items={items()}
      trigger={
        <span
          title={props.folder.path}
          class="inline-flex max-w-full items-center gap-2 border border-line px-2 py-1 font-mono text-meta text-text transition-colors hover:border-line-strong"
        >
          <Icon name="folder" size={12} class="shrink-0 text-dim" />
          <span class="max-w-40 truncate">{props.folder.name}</span>
          <Text variant="micro" tone="dim" class="shrink-0">
            {access()}
          </Text>
          <Icon name="chevron-down" size={10} class="shrink-0 text-dim" />
        </span>
      }
    />
  );
}

/** The thread's folders under the field, and the way out of a chooser that opened on the
 *  computer Hephaestus runs on, which may not be the one in front of the operator. */
export function FolderChips(props: {
  folders: ComposerFoldersApi | undefined;
  recalling: boolean;
  lg: boolean;
}): JSX.Element {
  return (
    <Show when={!props.recalling && props.folders}>
      {(folders) => (
        <Show when={folders().items().length > 0 || folders().choosing()}>
          <div
            class={cx(
              "flex flex-wrap items-center gap-1.5 pb-2.5",
              props.lg ? "px-4" : "px-3",
            )}
          >
            <For each={folders().items()} keyed={(f) => f.id}>
              {(folder) => <FolderChip folder={folder()} api={folders()} />}
            </For>
            <Show when={folders().choosing()}>
              <Text variant="caption" tone="dim" role="status">
                Choosing on the computer Hephaestus runs on…
              </Text>
              <button
                type="button"
                class="text-caption text-text underline underline-offset-2 hover:text-bright"
                onClick={() => folders().typeInstead()}
              >
                Type a path instead
              </button>
            </Show>
          </div>
        </Show>
      )}
    </Show>
  );
}
