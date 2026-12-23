import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  discardThen,
  errorText,
  Field,
  Input,
  Modal,
  Row,
  SavingFields,
  Stack,
  Text,
  toast,
} from "~/ui";
import { createFormSave } from "~/lib/createFormSave";
import { dateTime } from "~/lib/format";
import { updateIntegration } from "../data";
import type { Integration } from "../model";

/** Change a connector's address or credential. Mounted only while open. */
export function ConfigureConnectorDialog(props: {
  integration: Integration;
  onClose: () => void;
}): JSX.Element {
  const [url, setUrl] = createSignal(() => props.integration.baseUrl);
  const [key, setKey] = createSignal("");
  const saves = createFormSave();

  const dirty = () => url() !== props.integration.baseUrl || key() !== "";
  // A blank box means "leave what is stored", so it is no change to save.
  const changedUrl = () => {
    const next = url().trim();
    return next && next !== props.integration.baseUrl ? next : undefined;
  };
  const canSave = () =>
    (changedUrl() !== undefined || key().trim() !== "") && !saves.saving();

  const save = async () => {
    if (!canSave()) return;
    const { id, name } = props.integration;
    const sent = saves.start();
    if (!sent) return;
    try {
      await updateIntegration(id, {
        baseUrl: changedUrl(),
        credentials: key().trim() ? { token: key().trim() } : undefined,
      });
      toast.success(`Saved "${name}"`);
      if (sent.here()) props.onClose();
    } catch (err) {
      toast.error(`Couldn't save "${name}": ${errorText(err)}`);
    } finally {
      sent.done();
    }
  };

  return (
    <Modal
      open
      onClose={props.onClose}
      dirty={dirty()}
      onSubmit={() => void save()}
      title={`Configure ${props.integration.name}`}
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
            disabled={!canSave()}
          >
            {saves.saving() ? "Saving…" : "Save"}
          </Button>
        </Row>
      }
    >
      <Stack gap={4}>
        <Show when={props.integration.description}>
          <Text variant="caption" tone="dim">
            {props.integration.description}
          </Text>
        </Show>

        <Row gap={4} align="center" class="flex-wrap">
          <Field label="Type" value={props.integration.type} />
          <Field label="ID" value={props.integration.id} />
        </Row>

        <SavingFields saving={saves.saving()}>
          <Input
            label="Base URL"
            value={url()}
            onInput={(e) => setUrl(e.currentTarget.value)}
            placeholder="https://api.example.com"
          />
          <Input
            label={
              props.integration.credentialRequired
                ? "API key or credential (required)"
                : "API key or credential (optional)"
            }
            type="password"
            value={key()}
            onInput={(e) => setKey(e.currentTarget.value)}
            placeholder={
              props.integration.configured
                ? "Leave blank to keep the stored credential"
                : "Paste your key here"
            }
          />
        </SavingFields>

        <Show when={props.integration.lastTestedAt}>
          {(at) => <Field label="Last tested" value={dateTime(at())} />}
        </Show>

        <Text variant="caption" tone="dim">
          Credentials are encrypted at rest and never read back. Save, then use
          Test on the card to check the credential before relying on it.
        </Text>
      </Stack>
    </Modal>
  );
}
