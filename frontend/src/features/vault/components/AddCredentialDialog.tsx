import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  discardThen,
  errorText,
  Input,
  Modal,
  SavingFields,
  Stack,
  Text,
  toast,
} from "~/ui";
import { createVaultEntry } from "../data";

const EMPTY_DRAFT = { name: "", username: "", url: "", password: "" };

/** Store one credential. Mounted only while open. */
export function AddCredentialDialog(props: {
  onClose: () => void;
}): JSX.Element {
  const [draft, setDraft] = createSignal({ ...EMPTY_DRAFT });
  const [error, setError] = createSignal<string | null>(null);
  const [busy, setBusy] = createSignal(false);

  const dirty = () => Object.values(draft()).some((value) => value !== "");
  const canSave = () => draft().name.trim() !== "" && !busy();
  const set = (field: keyof typeof EMPTY_DRAFT, value: string) => {
    setDraft((d) => ({ ...d, [field]: value }));
    setError(null);
  };

  const save = async () => {
    if (!canSave()) return;
    const input = { ...draft(), name: draft().name.trim() };
    setBusy(true);
    try {
      await createVaultEntry(input);
      toast.success(`Saved "${input.name}"`);
      props.onClose();
    } catch (err) {
      setError(`Couldn't save the credential: ${errorText(err)}`);
    } finally {
      setBusy(false);
    }
  };

  return (
    <Modal
      open
      onClose={props.onClose}
      dirty={dirty()}
      onSubmit={() => void save()}
      title="Add credential"
      footer={
        <>
          <Button
            variant="ghost"
            onClick={() => void discardThen(dirty(), props.onClose)}
          >
            Cancel
          </Button>
          <Button
            variant="primary"
            disabled={!canSave()}
            onClick={() => void save()}
          >
            Save
          </Button>
        </>
      }
    >
      <Stack gap={3}>
        <SavingFields saving={busy()}>
          <Input
            label="Name"
            value={draft().name}
            onInput={(e) => set("name", e.currentTarget.value)}
            placeholder="Production database"
          />
          <Input
            label="URL"
            value={draft().url}
            onInput={(e) => set("url", e.currentTarget.value)}
            placeholder="https://…"
          />
          <Input
            label="Username"
            value={draft().username}
            onInput={(e) => set("username", e.currentTarget.value)}
          />
          <Input
            label="Password"
            type="password"
            value={draft().password}
            onInput={(e) => set("password", e.currentTarget.value)}
            placeholder="••••••••"
          />
        </SavingFields>
        <Show when={error()}>
          <Text variant="caption" tone="alert">
            {error()}
          </Text>
        </Show>
      </Stack>
    </Modal>
  );
}
