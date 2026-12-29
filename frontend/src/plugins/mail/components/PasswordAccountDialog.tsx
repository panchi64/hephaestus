import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  discardThen,
  errorText,
  Input,
  Modal,
  Row,
  SavingFields,
  Select,
  Stack,
  Text,
  toast,
} from "~/ui";
import { createFormSave } from "~/lib/createFormSave";
import {
  ACCOUNT_KINDS,
  blankForm,
  editableKind,
  formOf,
  formProblems,
  toInput,
  withKind,
  type AccountForm,
  type AccountKind,
  type FormProblems,
} from "../accountForm";
import { createAccount, testAccount, updateAccount } from "../data";
import type { EmailAccount } from "../model";
import { ServerFields } from "./ServerFields";

/** Adds or edits an account. Mounted only while open. */
export function PasswordAccountDialog(props: {
  /** The account to edit; a new one without it. */
  account?: EmailAccount;
  kind: AccountKind;
  /** Picked a type while adding. */
  onKind: (kind: AccountKind) => void;
  onClose: () => void;
}): JSX.Element {
  // An account stored but not yet connected is edited from then on, so saving again can't
  // add a second one.
  const [stored, setStored] = createSignal(() => props.account);
  const [clean, setClean] = createSignal(() =>
    props.account ? formOf(props.account) : blankForm(props.kind),
  );
  /** Undefined until something is typed. `clean` follows the type, and this must not. */
  const [typed, setTyped] = createSignal<AccountForm>();
  const form = () => typed() ?? clean();
  const [problems, setProblems] = createSignal<FormProblems>({});
  const [failure, setFailure] = createSignal("");
  const saves = createFormSave();

  const nameOnly = () => {
    const account = stored();
    return account !== undefined && editableKind(account) === null;
  };
  const dirty = () => {
    const [now, then] = [form(), clean()];
    return (Object.keys(now) as (keyof AccountForm)[]).some(
      (key) => now[key] !== then[key],
    );
  };
  const change = (patch: Partial<AccountForm>): void => {
    setTyped((now) => ({ ...(now ?? clean()), ...patch }));
    setProblems({});
  };
  const pickKind = (value: string): void => {
    const kind = value as AccountKind;
    setTyped((now) => withKind(now ?? clean(), kind));
    setProblems({});
    props.onKind(kind);
  };

  const rename = async (account: EmailAccount): Promise<string> => {
    await updateAccount(account.id, { name: form().name.trim() });
    return "";
  };
  /** Stores the account, then connects to it. Resolves what refused the connection. */
  const connect = async (
    sent: AccountForm,
    kind: AccountKind,
    here: () => boolean,
  ): Promise<string> => {
    const before = stored();
    const input = toInput(sent, kind, before?.config);
    const saved = before
      ? await updateAccount(before.id, input)
      : await createAccount(kind === "jmap" ? "jmap" : "imap", input);
    if (here()) {
      setStored(() => saved);
      setClean(() => sent);
    }
    return (await testAccount(saved.id)).failure ?? "";
  };

  const submit = async (): Promise<void> => {
    const account = stored();
    const filled = form();
    const { kind } = props;
    if (!nameOnly()) {
      const found = formProblems(filled, kind, account !== undefined);
      setProblems(found);
      if (Object.keys(found).length > 0) return;
    } else if (filled.name.trim() === "") return;
    const sent = saves.start();
    if (!sent) return;
    setFailure("");
    const label = filled.name.trim() || filled.address.trim();
    try {
      const refused =
        nameOnly() && account
          ? await rename(account)
          : await connect(filled, kind, sent.here);
      if (!refused) {
        if (sent.here()) props.onClose();
        toast.success(props.account ? "Account saved" : `"${label}" connected`);
        return;
      }
      const message = `The account is saved, but it couldn't connect: ${refused}`;
      if (sent.here()) setFailure(message);
      else toast.error(message);
    } catch (err) {
      const message = `Couldn't save the account: ${errorText(err)}`;
      if (sent.here()) setFailure(message);
      else toast.error(message);
    } finally {
      sent.done();
    }
  };

  return (
    <Modal
      open
      onClose={props.onClose}
      dirty={dirty()}
      onSubmit={() => void submit()}
      title={stored() ? "Edit account" : "Add account"}
      footer={
        <Row gap={2}>
          <Button
            variant="ghost"
            onClick={() => void discardThen(dirty(), props.onClose)}
          >
            Cancel
          </Button>
          <Button
            variant="primary"
            pending={saves.saving()}
            pendingLabel={nameOnly() ? "Saving" : "Connecting"}
            disabled={
              nameOnly()
                ? !dirty() || !form().name.trim()
                : !dirty() && !failure()
            }
            onClick={() => void submit()}
          >
            {stored() ? "Save" : "Add account"}
          </Button>
        </Row>
      }
    >
      <Stack gap={4}>
        <SavingFields saving={saves.saving()}>
          <Show when={!stored()}>
            <Select
              label="Account type"
              value={props.kind}
              options={ACCOUNT_KINDS}
              onChange={pickKind}
            />
          </Show>
          <Input
            label="Account name"
            placeholder="e.g. Personal"
            hint={
              nameOnly()
                ? undefined
                : "Leave it blank to use the email address."
            }
            value={form().name}
            onInput={(e) => change({ name: e.currentTarget.value })}
          />
          <Show when={!nameOnly()}>
            <ServerFields
              kind={props.kind}
              form={form()}
              problems={problems()}
              stored={stored() !== undefined}
              onChange={change}
            />
          </Show>
        </SavingFields>
        <Show when={failure()}>
          <Text variant="caption" tone="alert" as="p" class="break-words">
            {failure()}
          </Text>
        </Show>
      </Stack>
    </Modal>
  );
}
