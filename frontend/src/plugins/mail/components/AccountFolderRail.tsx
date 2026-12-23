import { For, Show, type Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import { EmptyState, ListRow, Panel, Resource, Stack, Text } from "~/ui";
import { refreshMail } from "../data";
import type { EmailAccount, EmailFolder } from "../model";

export interface AccountFolderRailProps {
  accounts: Accessor<EmailAccount[]>;
  folders: Accessor<EmailFolder[]>;
  selectedAccountId: string;
  /** "" when no folder is showing, as in the Spam view. */
  selectedFolderId: string;
  /** Messages flagged as spam, left out when there are none. No count while unknown. */
  spam?: { count?: number };
  spamSelected: boolean;
  onAccountSelect: (account: EmailAccount) => void;
  onFolderSelect: (folder: EmailFolder) => void;
  onSpamSelect: () => void;
}

export function AccountFolderRail(props: AccountFolderRailProps): JSX.Element {
  return (
    <Stack gap={4}>
      <Panel label="Accounts" flush>
        <For each={props.accounts()}>
          {(account) => (
            <ListRow
              label={account.name}
              leading="mail"
              selected={account.id === props.selectedAccountId}
              onClick={() => props.onAccountSelect(account)}
              right={
                <Text variant="micro" tone="dim">
                  {account.provider}
                </Text>
              }
            />
          )}
        </For>
      </Panel>

      <Panel label="Folders" flush>
        <Resource
          data={props.folders}
          errorMessage="Couldn't load folders"
          onRetry={refreshMail}
          isEmpty={(folders) => folders.length === 0}
          empty={<EmptyState message="No folders" />}
        >
          {(folders) => (
            <For
              each={folders().filter(
                (f) => f.accountId === props.selectedAccountId,
              )}
            >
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
      </Panel>
    </Stack>
  );
}
