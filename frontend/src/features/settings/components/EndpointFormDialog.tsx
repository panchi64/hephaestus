import { createEffect, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  discardThen,
  Modal,
  SavingFields,
  Stack,
  useUnsavedGuard,
} from "~/ui";
import type { ModelEndpoint } from "~/lib/stores/models";
import { useEndpointEditor } from "../useEndpointEditor";
import { EndpointForm } from "./EndpointForm";
import { saveEndpointWithToast } from "./saveEndpoint";

/** Create/edit an endpoint in a modal; the caller says whether it's open and on which endpoint. */
export function EndpointFormDialog(props: {
  open: boolean;
  /** The endpoint being edited, or `null` to create a new one. */
  endpoint: ModelEndpoint | null;
  onClose: () => void;
}): JSX.Element {
  const editor = useEndpointEditor();
  const dirty = (): boolean => props.open && editor.dirty();
  useUnsavedGuard(dirty);

  // Seed the fields each time it opens, on whichever endpoint.
  createEffect(
    () => (props.open ? props.endpoint : undefined),
    (endpoint) => {
      if (endpoint !== undefined) editor.seed(endpoint);
    },
  );

  const [saving, setSaving] = createSignal(false);
  // A new endpoint can be saved as seeded; an existing one only once changed.
  const savable = (): boolean =>
    editor.valid() && !saving() && (!props.endpoint || editor.dirty());
  const save = async () => {
    if (!savable()) return;
    setSaving(true);
    try {
      const id = await saveEndpointWithToast(editor.target(), editor.values());
      if (id !== null) props.onClose();
    } finally {
      setSaving(false);
    }
  };

  return (
    <Modal
      open={props.open}
      onClose={props.onClose}
      dirty={dirty()}
      onSubmit={() => void save()}
      title={props.endpoint ? "Edit endpoint" : "Add endpoint"}
      class="max-w-lg"
    >
      <Stack gap={3}>
        <SavingFields saving={saving()}>
          <EndpointForm
            editing={!!props.endpoint}
            values={editor.values()}
            providerOptions={editor.providerOptions()}
            keyHint={editor.keyHint()}
            requiresKey={editor.requiresKey()}
            usesEffort={editor.usesEffort()}
            onChange={editor.onChange}
          />
        </SavingFields>
        <div class="flex justify-end gap-2">
          <Button
            variant="ghost"
            onClick={() => void discardThen(dirty(), props.onClose)}
          >
            Cancel
          </Button>
          <Button variant="primary" disabled={!savable()} onClick={save}>
            {saving() ? "Saving…" : "Save"}
          </Button>
        </div>
      </Stack>
    </Modal>
  );
}
