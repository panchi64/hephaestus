import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Input,
  Panel,
  Resource,
  Row,
  SavingFields,
  Stack,
  StatusFlag,
  Text,
  confirmThen,
  discardThen,
  toast,
} from "~/ui";
import { failureText } from "~/features/library/model";
import {
  deletePluginSecret,
  refreshSecrets,
  setPluginSecret,
  usePluginSecrets,
} from "../data";
import {
  currentManifest,
  secretRows,
  type Plugin,
  type SecretRow,
} from "../model";

/** The one secret form that is open and what has been typed into it. */
export interface SecretDraft {
  name: string;
  value: string;
  host: string;
}

export function hasSecretInput(draft: SecretDraft | null): boolean {
  return draft !== null && (draft.value !== "" || draft.host !== "");
}

function SetForm(props: {
  pluginId: string;
  row: SecretRow;
  draft: SecretDraft;
  onDraft: (draft: SecretDraft | null) => void;
  onSaved: (sent: SecretDraft) => void;
}): JSX.Element {
  const [busy, setBusy] = createSignal(false);
  const value = () => props.draft.value;
  const host = () => props.draft.host;
  function close(): void {
    props.onDraft(null);
  }

  async function save(): Promise<void> {
    if (!value() || busy()) return;
    const sent = props.draft;
    setBusy(true);
    try {
      await setPluginSecret(
        props.pluginId,
        props.row.name,
        value(),
        host().trim() || undefined,
      );
      toast.success(`${props.row.name} saved`);
      props.onSaved(sent);
    } catch (err) {
      toast.error(failureText(`Couldn't save ${props.row.name}`, err));
    } finally {
      setBusy(false);
    }
  }

  return (
    <form
      class="flex flex-col gap-2"
      onSubmit={(e) => {
        e.preventDefault();
        void save();
      }}
    >
      <SavingFields saving={busy()}>
        <Input
          type="password"
          autocomplete="off"
          label="Value"
          value={value()}
          onInput={(e) =>
            props.onDraft({ ...props.draft, value: e.currentTarget.value })
          }
        />
        <Input
          label="Host override (optional)"
          placeholder={props.row.declaredHost ?? props.row.host}
          hint="Defaults to the host the plugin declares."
          value={host()}
          onInput={(e) =>
            props.onDraft({ ...props.draft, host: e.currentTarget.value })
          }
        />
      </SavingFields>
      <Row gap={2}>
        <Button
          type="submit"
          variant="primary"
          size="sm"
          leading="check"
          disabled={!value() || busy()}
        >
          Save
        </Button>
        <Button
          variant="ghost"
          size="sm"
          onClick={() => void discardThen(hasSecretInput(props.draft), close)}
        >
          Cancel
        </Button>
      </Row>
    </form>
  );
}

/** Each secret the plugin declares, the host it is sent to, and whether a value
 *  is stored. Values are write-only. */
export function PluginSecrets(props: {
  plugin: Plugin;
  draft: SecretDraft | null;
  onDraft: (draft: SecretDraft | null) => void;
}): JSX.Element {
  const stored = usePluginSecrets(() => props.plugin.id);
  function setForm(name: string): void {
    props.onDraft({ name, value: "", host: "" });
  }
  // The draft outlives its form, so the one sent is told from a later one by identity.
  function closeForm(sent: SecretDraft): void {
    if (props.draft === sent) props.onDraft(null);
  }
  const open = (name: string): void => {
    void discardThen(hasSecretInput(props.draft), setForm.bind(null, name));
  };

  const rows = (): SecretRow[] =>
    secretRows(currentManifest(props.plugin)?.secrets ?? {}, stored());

  const remove = (row: SecretRow): Promise<boolean> => {
    // The page can move on while the question is open.
    const pluginId = props.plugin.id;
    return confirmThen({
      title: `Remove ${row.name}?`,
      detail:
        "The stored value is deleted. The plugin cannot use it until you set it again.",
      confirmLabel: "Remove",
      tone: "alert",
      run: () => deletePluginSecret(pluginId, row.name),
      success: `${row.name} removed`,
      failure: (err) => failureText(`Couldn't remove ${row.name}`, err),
    });
  };

  return (
    <Panel label="Secrets">
      <Resource
        data={stored}
        loadingLabel="Loading secrets"
        errorMessage="Couldn't load the secrets"
        onRetry={refreshSecrets}
        isEmpty={() => rows().length === 0}
        emptyMessage="No secrets"
        emptyHint="This plugin declares no secrets."
      >
        {() => (
          <Stack gap={4}>
            <For each={rows()} keyed={(row) => row.name}>
              {(row) => (
                <Stack gap={2}>
                  <div class="flex flex-wrap items-center justify-between gap-2">
                    <Stack gap={1}>
                      <Row gap={2} align="center" wrap>
                        <Text variant="code" tone="bright">
                          {row().name}
                        </Text>
                        <StatusFlag status={row().isSet ? "nominal" : "warn"}>
                          {row().isSet ? "SET" : "NOT SET"}
                        </StatusFlag>
                        <Show when={row().declaredHost === null}>
                          <Text variant="micro" tone="dim">
                            NOT DECLARED
                          </Text>
                        </Show>
                        <Show when={row().overridden}>
                          <Text variant="micro" tone="dim">
                            HOST OVERRIDDEN
                          </Text>
                        </Show>
                      </Row>
                      <Text variant="meta" tone="dim">
                        Sent to {row().host}
                      </Text>
                    </Stack>
                    <Show when={props.draft?.name !== row().name}>
                      <Row gap={2}>
                        <Button
                          variant="default"
                          size="sm"
                          leading="key"
                          onClick={() => open(row().name)}
                        >
                          {row().isSet ? "Replace" : "Set"}
                        </Button>
                        <Show when={row().isSet}>
                          <Button
                            variant="ghost"
                            size="sm"
                            leading="trash"
                            onClick={() => void remove(row())}
                          >
                            Remove
                          </Button>
                        </Show>
                      </Row>
                    </Show>
                  </div>
                  <Show
                    when={props.draft?.name === row().name ? props.draft : null}
                  >
                    {(draft) => (
                      <SetForm
                        pluginId={props.plugin.id}
                        row={row()}
                        draft={draft()}
                        onDraft={props.onDraft}
                        onSaved={closeForm}
                      />
                    )}
                  </Show>
                </Stack>
              )}
            </For>
          </Stack>
        )}
      </Resource>
    </Panel>
  );
}
