import { createEffect, createSignal, For } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Checkbox,
  discardThen,
  errorText,
  Input,
  Modal,
  Resource,
  SavingFields,
  Stack,
  Text,
  toast,
  useUnsavedGuard,
} from "~/ui";
import { createFormSave } from "~/lib/createFormSave";
import { issueAccessToken, refreshTokenScopes, useTokenScopes } from "../data";
import type { IssuedAccessToken } from "../model";

export function IssueTokenDialog(props: {
  open: boolean;
  onClose: () => void;
  onIssued: (token: IssuedAccessToken) => void;
}): JSX.Element {
  const scopes = useTokenScopes();
  const [label, setLabel] = createSignal("");
  const [chosen, setChosen] = createSignal<string[]>([]);
  const saves = createFormSave(() => props.open);
  const dirty = (): boolean =>
    props.open && (label().trim() !== "" || chosen().length > 0);
  useUnsavedGuard(dirty);

  createEffect(
    () => props.open,
    (open) => {
      if (!open) return;
      setLabel("");
      setChosen([]);
    },
  );

  const toggle = (id: string) =>
    setChosen((ids) =>
      ids.includes(id) ? ids.filter((s) => s !== id) : [...ids, id],
    );

  const savable = (): boolean =>
    label().trim() !== "" && chosen().length > 0 && !saves.saving();

  const submit = async (): Promise<void> => {
    if (!savable()) return;
    const sent = saves.start();
    if (!sent) return;
    try {
      const token = await issueAccessToken(label().trim(), chosen());
      if (sent.here()) props.onClose();
      // Even for a form since cancelled: this is the only time the token can be read.
      props.onIssued(token);
    } catch (err) {
      toast.error(`Couldn't issue the token. ${errorText(err)}`);
    } finally {
      sent.done();
    }
  };

  return (
    <Modal
      open={props.open}
      onClose={props.onClose}
      dirty={dirty()}
      onSubmit={() => void submit()}
      title="Issue access token"
      class="max-w-lg"
    >
      <Stack gap={3}>
        <SavingFields saving={saves.saving()}>
          <Input
            label="Label"
            value={label()}
            onInput={(e) => setLabel(e.currentTarget.value)}
            placeholder="laptop CLI"
            hint="How you'll recognize this token later. The token itself is shown only once."
          />
          <Stack gap={2}>
            <Text variant="label" tone="bright">
              Scopes
            </Text>
            <Text variant="caption" tone="dim">
              The token reaches only what you grant here. Anything outside its
              scopes is refused, including issuing tokens, the vault, backups,
              and the host shell, which no token can ever reach.
            </Text>
            <Resource
              data={scopes}
              errorMessage="Couldn't read the scopes"
              onRetry={refreshTokenScopes}
            >
              {(list) => (
                <For each={list()}>
                  {(scope) => (
                    <Stack gap={0}>
                      <Checkbox
                        label={scope.label}
                        checked={chosen().includes(scope.id)}
                        onChange={() => toggle(scope.id)}
                      />
                      <Text variant="caption" tone="dim" class="pl-6">
                        {scope.description}
                      </Text>
                    </Stack>
                  )}
                </For>
              )}
            </Resource>
          </Stack>
        </SavingFields>
        <div class="flex justify-end gap-2">
          <Button
            variant="ghost"
            onClick={() => void discardThen(dirty(), props.onClose)}
          >
            Cancel
          </Button>
          <Button variant="primary" disabled={!savable()} onClick={submit}>
            {saves.saving() ? "Issuing…" : "Issue"}
          </Button>
        </div>
      </Stack>
    </Modal>
  );
}
