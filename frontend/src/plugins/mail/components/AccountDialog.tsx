import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  accountService,
  editableKind,
  signInService,
  type AccountKind,
} from "../accountForm";
import type { EmailAccount } from "../model";
import { PasswordAccountDialog } from "./PasswordAccountDialog";
import { SignInDialog } from "./SignInDialog";

/** What the account dialog was opened for. */
export type AccountTask =
  { act: "add" } | { act: "edit" | "reconnect"; account: EmailAccount };

/** The dialog for one account task. Mounted only while open. */
export function AccountDialog(props: {
  task: AccountTask;
  onClose: () => void;
}): JSX.Element {
  const account = () =>
    props.task.act === "add" ? undefined : props.task.account;
  const [kind, setKind] = createSignal<AccountKind>(() => {
    const { task } = props;
    if (task.act === "add") return "google";
    if (task.act === "edit") return editableKind(task.account) ?? "imap";
    return accountService(task.account) ?? "google";
  });

  return (
    <Show
      when={signInService(kind())}
      fallback={
        <PasswordAccountDialog
          account={account()}
          kind={kind()}
          onKind={setKind}
          onClose={props.onClose}
        />
      }
    >
      {(service) => (
        <SignInDialog
          account={account()}
          service={service()}
          onKind={setKind}
          onClose={props.onClose}
        />
      )}
    </Show>
  );
}
