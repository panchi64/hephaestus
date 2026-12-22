import { createSignal, Show, type Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  discardThen,
  errorText,
  Input,
  Modal,
  Resource,
  Row,
  Select,
  SavingFields,
  Stack,
  Text,
  toast,
} from "~/ui";
import { createFormSave } from "~/lib/createFormSave";
import { plural } from "~/lib/format";
import { createSettled } from "~/lib/settled";
import {
  configureIntegration,
  refreshIntegrationPresets,
  useIntegrationPresets,
} from "../data";
import type { IntegrationPreset } from "../model";

/** Add a connector from the preset catalogue. Mounted only while open. */
export function AddConnectorDialog(props: {
  onClose: () => void;
}): JSX.Element {
  const presets = useIntegrationPresets();
  const [picked, setPicked] = createSignal("");
  const [name, setName] = createSignal("");
  const [url, setUrl] = createSignal("");
  const [key, setKey] = createSignal("");
  const saves = createFormSave();
  const settled = createSettled(presets);

  const dirty = () => [name(), url(), key()].some((v) => v !== "");
  const choose = (all: IntegrationPreset[] | undefined) =>
    all?.find((p) => p.id === picked()) ?? all?.[0];

  const save = async () => {
    const preset = choose(settled.value());
    const sent = preset ? saves.start() : null;
    if (!preset || !sent) return;
    try {
      const created = await configureIntegration({
        preset: preset.id,
        name: name().trim() || undefined,
        baseUrl: url().trim() || undefined,
        credentials: key().trim() ? { token: key().trim() } : undefined,
      });
      toast.success(`Added "${created.name}". Use Test to check it.`);
      if (sent.here()) props.onClose();
    } catch (err) {
      toast.error(`Couldn't add the connector: ${errorText(err)}`);
    } finally {
      sent.done();
    }
  };

  const form = (all: Accessor<IntegrationPreset[]>): JSX.Element => {
    const preset = () => choose(all());
    return (
      <Stack gap={4}>
        <Select
          label="Service"
          value={preset()?.id ?? ""}
          onChange={setPicked}
          options={all().map((p) => ({ value: p.id, label: p.name }))}
        />
        <Show when={preset()}>
          {(chosenPreset) => (
            <Stack gap={4}>
              <Text variant="caption" tone="dim">
                {chosenPreset().description}
              </Text>
              <Input
                label="Name (optional)"
                value={name()}
                onInput={(e) => setName(e.currentTarget.value)}
                placeholder={chosenPreset().name}
              />
              <Input
                label="Base URL (optional, for a self-hosted instance)"
                value={url()}
                onInput={(e) => setUrl(e.currentTarget.value)}
                placeholder={chosenPreset().baseUrl}
              />
              <Input
                label={
                  chosenPreset().credentialRequired
                    ? "API key or token (required)"
                    : "API key or token (optional)"
                }
                type="password"
                value={key()}
                onInput={(e) => setKey(e.currentTarget.value)}
                placeholder={
                  chosenPreset().credentialRequired
                    ? "Required for this connector"
                    : "Optional for this connector"
                }
              />
              <Text variant="caption" tone="dim">
                {plural(chosenPreset().actions.length, "action")} will be
                available, each switched on but untrusted, so it asks before it
                runs.
              </Text>
            </Stack>
          )}
        </Show>
      </Stack>
    );
  };

  return (
    <Modal
      open
      onClose={props.onClose}
      dirty={dirty()}
      onSubmit={() => void save()}
      title="Add connector"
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
            onClick={() => void save()}
            disabled={!choose(settled.value()) || saves.saving()}
          >
            {saves.saving() ? "Adding…" : "Add"}
          </Button>
        </Row>
      }
    >
      <SavingFields saving={saves.saving()}>
        <Resource data={presets} onRetry={refreshIntegrationPresets}>
          {form}
        </Resource>
      </SavingFields>
    </Modal>
  );
}
