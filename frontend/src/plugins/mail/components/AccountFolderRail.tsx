import { For, Show, type Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  EmptyState,
  ListRow,
  Panel,
  Resource,
  Stack,
  StatusFlag,
  Text,
} from "~/ui";
import { accountTypeLabel } from "../accountForm";
import { refreshMail } from "../data";
import type { EmailAccount, EmailFolder } from "../model";
import type { AccountTask } from "./AccountDialog";
import { AccountMenu } from "./AccountMenu";

export interface AccountFolderRailProps {
  accounts: Accessor<EmailAccount[]>;
  onAccountTask: (task: AccountTask) => void;
  onAccountRemoved: (account: EmailAccount) => void;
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

/** An account's state when it has one worth showing, else its type. */
function AccountState(props: { account: EmailAccount }): JSX.Element {
  return (
    <Show
      when={props.account.enabled}
      fallback={<StatusFlag>Paused</StatusFlag>}
    >
      <Show
        when={props.account.failure}
        fallback={
          <Text variant="micro" tone="dim">
            {accountTypeLabel(props.account)}
          </Text>
        }
      >
        <StatusFlag status="alert">Not connected</StatusFlag>
      </Show>
    </Show>
  );
}

export function AccountFolderRail(props: AccountFolderRailProps): JSX.Element {
  const selected = () =>
    props.accounts().find((a) => a.id === props.selectedAccountId);
  const failure = () => {
    const account = selected();
    return account?.enabled ? account.failure : null;
  };
  return (
    <Stack gap={4}>
      <Panel
        label="Accounts"
        meta={
          <Button
            variant="ghost"
            size="sm"
            leading="plus"
            aria-label="Add account"
            onClick={() => props.onAccountTask({ act: "add" })}
          >
            Add
          </Button>
        }
        flush
      >
        <For each={props.accounts()}>
          {(account) => (
            <div
              class={[
                "flex items-center",
                { "bg-raised": account.id === props.selectedAccountId },
              ]}
            >
              <ListRow
                class="min-w-0 flex-1"
                label={account.name}
                description={<AccountState account={account} />}
                selected={account.id === props.selectedAccountId}
                onClick={() => props.onAccountSelect(account)}
              />
              <AccountMenu
                account={account}
                onEdit={(picked) =>
                  props.onAccountTask({ act: "edit", account: picked })
                }
                onReconnect={(picked) =>
                  props.onAccountTask({ act: "reconnect", account: picked })
                }
                onRemoved={props.onAccountRemoved}
              />
            </div>
          )}
        </For>
        <Show when={failure()}>
          <Text
            variant="caption"
            tone="alert"
            as="p"
            class="border-t border-line px-3 py-2 break-words"
          >
            {`Couldn't connect: ${failure()}`}
          </Text>
        </Show>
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
