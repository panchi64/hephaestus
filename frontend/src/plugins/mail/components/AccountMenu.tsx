import type { JSX } from "@solidjs/web";
import { confirmThen, errorText, Icon, Menu, toast, type MenuItem } from "~/ui";
import { createInFlight } from "~/lib/inFlight";
import { removeAccount, testAccount, updateAccount } from "../data";
import type { EmailAccount } from "../model";

export interface AccountMenuProps {
  account: EmailAccount;
  onEdit: (account: EmailAccount) => void;
  onReconnect: (account: EmailAccount) => void;
  onRemoved: (account: EmailAccount) => void;
}

/** What can be done to one account, from its row. */
export function AccountMenu(props: AccountMenuProps): JSX.Element {
  const running = createInFlight<"test" | "pause">();

  const test = async (): Promise<void> => {
    const { id, name } = props.account;
    try {
      const { failure } = await testAccount(id);
      if (failure) toast.error(`"${name}" couldn't connect: ${failure}`);
      else toast.success(`"${name}" is connected`);
    } catch (err) {
      toast.error(`Couldn't test "${name}": ${errorText(err)}`);
    }
  };

  const togglePause = async (): Promise<void> => {
    const { id, name, enabled } = props.account;
    try {
      await updateAccount(id, { enabled: !enabled });
    } catch (err) {
      toast.error(
        `Couldn't ${enabled ? "pause" : "resume"} "${name}": ${errorText(err)}`,
      );
    }
  };

  const remove = async (): Promise<void> => {
    const { account } = props;
    const removed = await confirmThen({
      title: `Remove "${account.name}"?`,
      detail:
        "Its mail and drafts are deleted from Hephaestus. The mail on the server stays.",
      confirmLabel: "Remove",
      tone: "alert",
      run: () => removeAccount(account.id),
      success: `"${account.name}" removed`,
      failure: (err) => `Couldn't remove "${account.name}": ${errorText(err)}`,
    });
    if (removed) props.onRemoved(account);
  };

  const items = (): MenuItem[] => [
    {
      label: "Edit",
      icon: "edit",
      onSelect: () => props.onEdit(props.account),
    },
    {
      label: "Test connection",
      icon: "refresh",
      pending: running.has("test"),
      onSelect: () => void running.run("test", test),
    },
    ...(props.account.signsIn
      ? [
          {
            label: "Reconnect",
            icon: "key",
            onSelect: () => props.onReconnect(props.account),
          } satisfies MenuItem,
        ]
      : []),
    {
      label: props.account.enabled ? "Pause" : "Resume",
      icon: props.account.enabled ? "pause" : "play",
      pending: running.has("pause"),
      onSelect: () => void running.run("pause", togglePause),
    },
    {
      label: "Remove",
      icon: "trash",
      danger: true,
      separated: true,
      onSelect: () => void remove(),
    },
  ];

  return (
    <Menu
      trigger={
        <span class="flex size-8 items-center justify-center text-dim hover:text-bright">
          <span class="sr-only">{`Actions for ${props.account.name}`}</span>
          <Icon name="more" size={14} />
        </span>
      }
      items={items()}
    />
  );
}
