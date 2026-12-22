import { createEffect, createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Modal,
  Stack,
  Text,
  discardThen,
  errorText,
  toast,
} from "~/ui";
import { createFormSave } from "~/lib/createFormSave";
import { failureText } from "~/features/library/model";
import { createSkill, skillErrorField } from "../data";
import {
  SkillIdentityFields,
  type SkillFieldErrors,
} from "./SkillIdentityFields";

/** Create a skill from its two required fields. The body is written afterwards
 *  in the editor, so this dialog only asks for what the backend requires up
 *  front — and shows whatever it rejects, on the field it named. */
export function NewSkillDialog(props: {
  open: boolean;
  onClose: () => void;
  onCreated: (id: string) => void;
}): JSX.Element {
  const [name, setName] = createSignal("");
  const [description, setDescription] = createSignal("");
  const [errors, setErrors] = createSignal<SkillFieldErrors>({});
  const [formError, setFormError] = createSignal("");
  const saves = createFormSave(() => props.open);

  // Reset each time the dialog opens, so a previous rejection doesn't linger.
  createEffect(
    () => props.open,
    (open) => {
      if (!open) return;
      setName("");
      setDescription("");
      setErrors({});
      setFormError("");
    },
  );

  const canSubmit = () =>
    name().trim() !== "" && description().trim() !== "" && !saves.saving();

  const dirty = () => name() !== "" || description() !== "";
  const cancel = () => void discardThen(dirty(), props.onClose);

  async function submit(): Promise<void> {
    if (!canSubmit()) return;
    setErrors({});
    setFormError("");
    const label = name().trim();
    const sent = saves.start();
    if (!sent) return;
    try {
      const skill = await createSkill(label, description().trim());
      if (sent.here()) props.onCreated(skill.id);
      else toast.success(`Created "${label}" as a draft`);
    } catch (err) {
      const reason = failureText("Couldn't create the skill", err);
      const field = skillErrorField(err);
      if (!sent.here()) toast.error(reason);
      else if (field === "name" || field === "description") {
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
      title="New skill"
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
          Talos matches on the description, so say what the skill does and when
          to reach for it. A new skill starts as a draft.
        </Text>
        <SkillIdentityFields
          name={name()}
          description={description()}
          onNameInput={setName}
          onDescriptionInput={setDescription}
          errors={errors()}
          disabled={saves.saving()}
          autofocus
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
