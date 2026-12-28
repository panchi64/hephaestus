import { For, Show, type Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  EmptyState,
  ListRow,
  MenuItems,
  Panel,
  Popover,
  Resource,
  Text,
} from "~/ui";
import { refreshMail } from "../data";
import { setFoldersCollapsed } from "../folderColumn";
import type { EmailFolder } from "../model";

export interface FolderListProps {
  folders: Accessor<EmailFolder[]>;
  /** "" when no folder is showing, as in the Spam view. */
  selectedFolderId: string;
  /** Messages flagged as spam, left out when there are none. No count while unknown. */
  spam?: { count?: number };
  spamSelected: boolean;
  onFolderSelect: (folder: EmailFolder) => void;
  onSpamSelect: () => void;
}

function FolderList(props: FolderListProps): JSX.Element {
  return (
    <>
      <Resource
        data={props.folders}
        errorMessage="Couldn't load folders"
        onRetry={refreshMail}
        isEmpty={(folders) => folders.length === 0}
        empty={<EmptyState message="No folders" />}
      >
        {(folders) => (
          <For each={folders()}>
            {(folder) => (
              <ListRow
                label={folder.name}
                selected={folder.id === props.selectedFolderId}
                onClick={() => props.onFolderSelect(folder)}
                right={
                  <Show when={folder.count > 0}>
                    <Text variant="micro" tone="bright">
                      {folder.count}
                    </Text>
                  </Show>
                }
              />
            )}
          </For>
        )}
      </Resource>
      <Show when={props.spam}>
        {(spam) => (
          <ListRow
            label="Spam flagged"
            selected={props.spamSelected}
            onClick={() => props.onSpamSelect()}
            right={
              <Text variant="micro" tone="bright">
                {spam().count ?? "—"}
              </Text>
            }
          />
        )}
      </Show>
    </>
  );
}

/** The folders as a column beside the messages, which its band can close. */
export function FolderColumn(props: FolderListProps): JSX.Element {
  return (
    <Panel
      label="Folders"
      meta={
        <Button
          variant="ghost"
          size="sm"
          leading="chevron-left"
          aria-label="Collapse folders"
          title="Collapse folders"
          onClick={() => setFoldersCollapsed(true)}
        />
      }
      flush
    >
      <FolderList {...props} />
    </Panel>
  );
}

/** The folders as a dropdown, for when the column is closed or doesn't fit. */
export function FolderMenu(
  props: FolderListProps & {
    /** Leaves out the word, where the band has no room for it. */
    iconOnly: boolean;
  },
): JSX.Element {
  return (
    <Popover
      align="right"
      panelClass="scrollbar-thin w-56 overflow-y-auto py-1"
      trigger={({ open, setOpen }) => (
        <Button
          variant="ghost"
          size="sm"
          leading="folder"
          trailing="chevron-down"
          aria-label="Folders"
          aria-haspopup="menu"
          aria-expanded={open() ? "true" : "false"}
          onClick={() => setOpen(true)}
        >
          <Show when={!props.iconOnly}>Folders</Show>
        </Button>
      )}
      panel={({ close }) => (
        <>
          <FolderList
            folders={props.folders}
            selectedFolderId={props.selectedFolderId}
            spam={props.spam}
            spamSelected={props.spamSelected}
            onFolderSelect={(folder) => {
              close();
              props.onFolderSelect(folder);
            }}
            onSpamSelect={() => {
              close();
              props.onSpamSelect();
            }}
          />
          {/* A narrower window has no room for the column. */}
          <div class="mt-1 border-t border-line pt-1 max-lg:hidden">
            <MenuItems
              close={close}
              items={[
                {
                  label: "Show as a column",
                  icon: "chevron-right",
                  onSelect: () => setFoldersCollapsed(false),
                },
              ]}
            />
          </div>
        </>
      )}
    />
  );
}
