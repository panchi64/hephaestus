import { For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  confirmThen,
  errorText,
  ListRow,
  MenuItems,
  Popover,
  StatusDot,
  StatusFlag,
  Text,
  toast,
  type MenuItem,
} from "~/ui";
import { createInFlight } from "~/lib/inFlight";
import { removeAccount, testAccount, updateAccount } from "../data";
import type { EmailAccount } from "../model";
import type { AccountTask } from "./AccountDialog";

export interface AccountPickerProps {
  accounts: EmailAccount[];
  /** The account whose mailbox is open, which the actions act on. */
  selected: EmailAccount;
  onSelect: (account: EmailAccount) => void;
  onTask: (task: AccountTask) => void;
}

const failing = (account: EmailAccount): boolean =>
  account.enabled && account.failure !== null;

/** The header's account dropdown: which mailbox is open, and what can be done to it. */
export function AccountPicker(props: AccountPickerProps): JSX.Element {
  const running = createInFlight();

  const test = async (account: EmailAccount): Promise<void> => {
    const { id, name } = account;
    try {
      const { failure } = await testAccount(id);
      if (failure) toast.error(`"${name}" couldn't connect: ${failure}`);
      else toast.success(`"${name}" is connected`);
    } catch (err) {
      toast.error(`Couldn't test "${name}": ${errorText(err)}`);
    }
  };

  const togglePause = async (account: EmailAccount): Promise<void> => {
    const { id, name, enabled } = account;
    try {
      await updateAccount(id, { enabled: !enabled });
    } catch (err) {
      toast.error(
        `Couldn't ${enabled ? "pause" : "resume"} "${name}": ${errorText(err)}`,
      );
    }
  };

  const remove = (account: EmailAccount): Promise<boolean> =>
    confirmThen({
      title: `Remove "${account.name}"?`,
      detail:
        "Its mail and drafts are deleted from Hephaestus. The mail on the server stays.",
      confirmLabel: "Remove",
      tone: "alert",
      run: () => removeAccount(account.id),
      success: `"${account.name}" removed`,
      failure: (err) => `Couldn't remove "${account.name}": ${errorText(err)}`,
    });

  const actions = (account: EmailAccount): MenuItem[] => [
    {
      label: "Edit",
      icon: "edit",
      onSelect: () => props.onTask({ act: "edit", account }),
    },
    {
      label: "Test connection",
      icon: "refresh",
      pending: running.has(`test:${account.id}`),
      onSelect: () =>
        void running.run(`test:${account.id}`, () => test(account)),
    },
    ...(account.signsIn
      ? [
          {
            label: "Reconnect",
            icon: "key",
            onSelect: () => props.onTask({ act: "reconnect", account }),
          } satisfies MenuItem,
        ]
      : []),
    {
      label: account.enabled ? "Pause" : "Resume",
      icon: account.enabled ? "pause" : "play",
      pending: running.has(`pause:${account.id}`),
      onSelect: () =>
        void running.run(`pause:${account.id}`, () => togglePause(account)),
    },
    {
      label: "Remove",
      icon: "trash",
      danger: true,
      separated: true,
      onSelect: () => void remove(account),
    },
  ];

  return (
    <Popover
      align="right"
      panelClass="w-72 max-w-[calc(100vw-2rem)] py-1"
      trigger={({ open, setOpen }) => (
        <Button
          trailing="chevron-down"
          aria-haspopup="menu"
          aria-expanded={open() ? "true" : "false"}
          aria-label={`Account: ${props.selected.name}${failing(props.selected) ? ", not connected" : ""}`}
          onClick={() => setOpen(true)}
        >
          <Show when={failing(props.selected)}>
            <StatusDot status="alert" />
          </Show>
          <span class="max-w-24 truncate sm:max-w-48">
            {props.selected.name}
          </span>
        </Button>
      )}
      panel={({ close }) => (
        <>
          <For each={props.accounts}>
            {(account) => (
              <ListRow
                label={account.name}
                description={
                  account.address === account.name ? undefined : account.address
                }
                selected={account.id === props.selected.id}
                right={<AccountState account={account} />}
                onClick={() => {
                  close();
                  props.onSelect(account);
                }}
              />
            )}
          </For>
          <MenuItems
            close={close}
            items={[
              {
                label: "Add account",
                icon: "plus",
                onSelect: () => props.onTask({ act: "add" }),
              },
            ]}
          />
          <div class="mt-1 border-t border-line px-3 pt-3 pb-1">
            <Text variant="plate" tone="dim" as="p" class="truncate">
              {props.selected.name}
            </Text>
            <Show when={failing(props.selected)}>
              <Text
                variant="caption"
                tone="alert"
                as="p"
                class="mt-1 break-words"
              >
                {`Couldn't connect: ${props.selected.failure}`}
              </Text>
            </Show>
          </div>
          <MenuItems close={close} items={actions(props.selected)} />
        </>
      )}
    />
  );
}

/** What is out of the ordinary about an account; nothing while it works. */
function AccountState(props: { account: EmailAccount }): JSX.Element {
  return (
    <Show
      when={props.account.enabled}
      fallback={<StatusFlag>Paused</StatusFlag>}
    >
      <Show when={props.account.failure}>
        <StatusFlag status="alert">Not connected</StatusFlag>
      </Show>
    </Show>
  );
}
