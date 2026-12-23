import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  confirmThen,
  discardThen,
  errorText,
  Input,
  Modal,
  Resource,
  SavingFields,
  SettingList,
  SettingRow,
  Stack,
  StatusFlag,
  Text,
  toast,
  useUnsavedGuard,
} from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { createFormSave } from "~/lib/createFormSave";
import {
  clearCredential,
  refreshCredentials,
  setCredential,
  useCredentials,
} from "../data";
import type { ServiceCredential } from "../model";

/** The operator's keys for the outbound services the system calls, one row per service
 *  the backend declares. Keys are write-only. */
export function ApiTokensScreen(): JSX.Element {
  const credentials = useCredentials();

  const [editing, setEditing] = createSignal<ServiceCredential | null>(null);
  const [apiKey, setApiKey] = createSignal("");
  const saves = createFormSave(editing);
  const dirty = (): boolean => editing() !== null && apiKey().trim() !== "";
  useUnsavedGuard(dirty);

  const openSet = (credential: ServiceCredential) => {
    setEditing(credential);
    setApiKey("");
  };
  const close = () => {
    setEditing(null);
    setApiKey("");
  };

  const save = async () => {
    const target = editing();
    if (!target || !apiKey().trim()) return;
    const sent = saves.start();
    if (!sent) return;
    try {
      await setCredential(target.service, apiKey().trim());
      toast.success(`${target.label} key saved`);
      if (sent.here()) close();
    } catch (err) {
      toast.error(`Couldn't save the ${target.label} key. ${errorText(err)}`);
    } finally {
      sent.done();
    }
  };

  const remove = (credential: ServiceCredential) =>
    confirmThen({
      title: `Remove the ${credential.label} key?`,
      detail:
        "Features using this service fall back to their default, or stop working, until a new key is set.",
      confirmLabel: "Remove",
      tone: "alert",
      run: () => clearCredential(credential.service),
      success: `${credential.label} key removed`,
      failure: (err) =>
        `Couldn't remove the ${credential.label} key. ${errorText(err)}`,
    });

  return (
    <Stack gap={6}>
      <SettingsPageHeader section="service-keys" />

      <Resource
        data={credentials}
        errorMessage="Couldn't read the service keys"
        onRetry={refreshCredentials}
      >
        {(rows) => (
          <SettingList>
            <For each={rows()}>
              {(credential) => (
                <SettingRow
                  label={credential.label}
                  description={credential.purpose}
                  status={
                    <Show when={credential.hasKey}>
                      <StatusFlag status="nominal">Key set</StatusFlag>
                    </Show>
                  }
                >
                  <Button
                    variant="ghost"
                    size="sm"
                    href={credential.docsUrl}
                    external
                    title={credential.docsUrl}
                  >
                    Get key ↗
                  </Button>
                  <Show when={credential.hasKey}>
                    <Button
                      variant="ghost"
                      size="sm"
                      leading="trash"
                      onClick={() => void remove(credential)}
                    >
                      Remove
                    </Button>
                  </Show>
                  <Button
                    size="sm"
                    leading="key"
                    onClick={() => openSet(credential)}
                  >
                    {credential.hasKey ? "Update" : "Set key"}
                  </Button>
                </SettingRow>
              )}
            </For>
          </SettingList>
        )}
      </Resource>

      <Modal
        open={editing() !== null}
        onClose={close}
        dirty={dirty()}
        onSubmit={() => void save()}
        title={editing() ? `${editing()!.label}: API key` : ""}
        class="max-w-lg"
      >
        <Stack gap={3}>
          <Text variant="caption" tone="dim">
            {editing()?.purpose}
          </Text>
          <SavingFields saving={saves.saving()}>
            <Input
              label={
                editing()?.hasKey
                  ? "API key (replaces the stored one)"
                  : "API key"
              }
              type="password"
              value={apiKey()}
              onInput={(e) => setApiKey(e.currentTarget.value)}
              placeholder="••••••••"
              hint="Sealed at rest and never shown again after saving."
            />
          </SavingFields>
          <div class="flex justify-end gap-2">
            <Button
              variant="ghost"
              onClick={() => void discardThen(dirty(), close)}
            >
              Cancel
            </Button>
            <Button
              variant="primary"
              disabled={!apiKey().trim() || saves.saving()}
              onClick={save}
            >
              {saves.saving() ? "Saving…" : "Save"}
            </Button>
          </div>
        </Stack>
      </Modal>
    </Stack>
  );
}
