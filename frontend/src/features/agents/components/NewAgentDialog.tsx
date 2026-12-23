import { createEffect, createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Modal,
  Select,
  SavingFields,
  Stack,
  Text,
  discardThen,
  errorText,
  toast,
} from "~/ui";
import { createFormSave } from "~/lib/createFormSave";
import { IdentityFields } from "~/features/library";
import { failureText } from "~/features/library/model";
import { agentErrorField, createAgent, useAgentClassesSettled } from "../data";
import { AGENT_DESCRIPTION_MAX, AGENT_NAME_PATTERN } from "../model";
import { ModelPicker, type ModelChoice } from "./ModelPicker";

const NO_MODEL: ModelChoice = { endpointId: null, model: null };

type Errors = Partial<Record<"name" | "description" | "agent_class", string>>;

/** Create an agent from the fields that identify it (name, description, class) and the
 *  model it runs on. Everything else is set in the editor; a new agent starts as a draft. */
export function NewAgentDialog(props: {
  open: boolean;
  onClose: () => void;
  onCreated: (id: string) => void;
}): JSX.Element {
  const [name, setName] = createSignal("");
  const [description, setDescription] = createSignal("");
  // Unset means the backend's default class, which is also what the picker shows.
  const [agentClass, setAgentClass] = createSignal<string | undefined>();
  const [model, setModel] = createSignal<ModelChoice>(NO_MODEL);
  const [errors, setErrors] = createSignal<Errors>({});
  const [formError, setFormError] = createSignal("");
  const saves = createFormSave(() => props.open);
  const classes = useAgentClassesSettled();
  const classOptions = () =>
    (classes.value()?.classes ?? [])
      .filter((c) => c.assignable)
      .map((c) => ({
        value: c.key,
        label: c.display,
        description: c.role,
      }));
  const shownClass = () => agentClass() ?? classes.value()?.defaultClass;

  createEffect(
    () => props.open,
    (open) => {
      if (!open) return;
      setName("");
      setDescription("");
      setAgentClass(undefined);
      setModel(NO_MODEL);
      setErrors({});
      setFormError("");
    },
  );

  // No Create before the catalog lands: the class would go out unseen.
  const canSubmit = () =>
    name().trim() !== "" &&
    description().trim() !== "" &&
    classOptions().length > 0 &&
    !saves.saving();
  const dirty = () =>
    name() !== "" ||
    description() !== "" ||
    agentClass() !== undefined ||
    model().model !== null;
  const cancel = () => void discardThen(dirty(), props.onClose);
  const classHint = (): string =>
    errors().agent_class ??
    (classes.failed()
      ? "Couldn't load the agent classes."
      : "Fixes its role, how it reports, and the sound of its callsign.");

  async function submit(): Promise<void> {
    if (!canSubmit()) return;
    setErrors({});
    setFormError("");
    const label = name().trim();
    const sent = saves.start();
    if (!sent) return;
    try {
      const agent = await createAgent({
        name: label,
        description: description().trim(),
        agent_class: shownClass(),
        endpoint_id: model().endpointId,
        model: model().model,
      });
      if (sent.here()) props.onCreated(agent.id);
      else toast.success(`Created "${label}" as a draft`);
    } catch (err) {
      const reason = failureText("Couldn't create the agent", err);
      const field = agentErrorField(err);
      if (!sent.here()) toast.error(reason);
      else if (
        field === "name" ||
        field === "description" ||
        field === "agent_class"
      ) {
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
      title="New agent"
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
          A new agent starts as a draft. Publish it once its instructions and
          limits read right.
        </Text>
        <SavingFields saving={saves.saving()}>
          <IdentityFields
            name={name()}
            description={description()}
            onNameInput={setName}
            onDescriptionInput={setDescription}
            namePattern={AGENT_NAME_PATTERN}
            patternHint="lowercase letters, digits, hyphens and underscores only"
            descriptionMax={AGENT_DESCRIPTION_MAX}
            namePlaceholder="code-reviewer"
            descriptionPlaceholder="What this agent is for and when to hand work to it."
            errors={errors()}
            autofocus
          />
          <Select
            label="Class"
            options={classOptions()}
            value={shownClass()}
            onChange={setAgentClass}
            invalid={Boolean(errors().agent_class || classes.failed())}
            hint={classHint()}
          />
          <Stack gap={1}>
            <Text variant="caption">Model</Text>
            <ModelPicker value={model()} onChange={setModel} />
            <Text variant="caption" tone="dim">
              What it runs on wherever it is launched. The default is the
              sub-agent model, or the launching agent's own.
            </Text>
          </Stack>
        </SavingFields>
        <Show when={formError()}>
          <Text variant="caption" tone="alert">
            {formError()}
          </Text>
        </Show>
      </Stack>
    </Modal>
  );
}
