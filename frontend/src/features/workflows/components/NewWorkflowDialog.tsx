import { createEffect, createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Modal,
  Stack,
  Text,
  Textarea,
  discardThen,
  errorText,
  toast,
} from "~/ui";
import { createFormSave } from "~/lib/createFormSave";
import { failureText } from "~/features/library/model";
import { createWorkflow, workflowErrorField } from "../data";
import { charCount, WORKFLOW_BODY_MAX } from "../model";
import { WorkflowFields, type WorkflowFieldErrors } from "./WorkflowFields";

/**
 * Create a workflow from the two things it cannot exist without: the name it is typed
 * by, and the template that name stands for.
 *
 * The picker copy — title, description, argument hint — is asked for in the editor
 * instead, because it is far easier to write a one-line description of a template that
 * is already on screen than of one still in your head.
 */
export function NewWorkflowDialog(props: {
  open: boolean;
  onClose: () => void;
  onCreated: (id: string) => void;
}): JSX.Element {
  const [name, setName] = createSignal("");
  const [body, setBody] = createSignal("");
  const [errors, setErrors] = createSignal<WorkflowFieldErrors>({});
  const [formError, setFormError] = createSignal("");
  const saves = createFormSave(() => props.open);

  // Reset each time the dialog opens, so a previous rejection doesn't linger.
  createEffect(
    () => props.open,
    (open) => {
      if (!open) return;
      setName("");
      setBody("");
      setErrors({});
      setFormError("");
    },
  );

  const canSubmit = () =>
    name().trim() !== "" && body().trim() !== "" && !saves.saving();

  const dirty = () => name() !== "" || body() !== "";
  const cancel = () => void discardThen(dirty(), props.onClose);

  async function submit(): Promise<void> {
    if (!canSubmit()) return;
    setErrors({});
    setFormError("");
    const label = name().trim();
    const sent = saves.start();
    if (!sent) return;
    try {
      const workflow = await createWorkflow(label, body().trim());
      if (sent.here()) props.onCreated(workflow.id);
      else toast.success(`Created "/${label}"`);
    } catch (err) {
      const reason = failureText("Couldn't create the workflow", err);
      const field = workflowErrorField(err);
      if (!sent.here()) toast.error(reason);
      else if (field === "name" || field === "body") {
        setErrors({ [field]: errorText(err) });
      } else {
        setFormError(reason);
      }
    } finally {
      sent.done();
    }
  }

  return (
    <Modal
      open={props.open}
      dirty={dirty()}
      onClose={props.onClose}
      onSubmit={() => void submit()}
      title="New workflow"
      footer={
        <>
          <Button variant="ghost" onClick={cancel}>
            Cancel
          </Button>
          <Button
            variant="primary"
            leading="check"
            disabled={!canSubmit()}
            onClick={() => void submit()}
          >
            Create
          </Button>
        </>
      }
    >
      <Stack gap={3}>
        <Text variant="caption" tone="dim">
          Typing /NAME in the composer puts this template in front of the model
          for that turn. Only you can reach it: Talos is never shown the list.
        </Text>
        <WorkflowFields
          compact
          name={name()}
          title=""
          description=""
          argumentHint=""
          onNameInput={setName}
          onTitleInput={() => {}}
          onDescriptionInput={() => {}}
          onArgumentHintInput={() => {}}
          errors={errors()}
          disabled={saves.saving()}
          autofocus
        />
        <Textarea
          label="Template"
          value={body()}
          disabled={saves.saving()}
          invalid={Boolean(errors().body) || body().length > WORKFLOW_BODY_MAX}
          hint={errors().body ?? charCount(body(), WORKFLOW_BODY_MAX)}
          placeholder="Summarise what changed since yesterday, grouped by area."
          rows={6}
          onInput={(e) => setBody(e.currentTarget.value)}
        />
        <Show when={formError()}>
          <Text variant="caption" tone="alert">
            {formError()}
          </Text>
        </Show>
      </Stack>
    </Modal>
  );
}
