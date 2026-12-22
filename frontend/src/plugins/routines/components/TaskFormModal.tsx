import {
  createEffect,
  createMemo,
  createSignal,
  createStore,
  For,
  Show,
} from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Checkbox,
  Input,
  Modal,
  Resource,
  Row,
  Select,
  SavingFields,
  Stack,
  Text,
  Textarea,
  discardThen,
  toast,
} from "~/ui";
import { pickableAgents, useAgentsSettled } from "~/features/agents";
import {
  createTask,
  refreshApprovalScopes,
  taskErrorMessage,
  updateTask,
  useApprovalScopes,
} from "../data";
import {
  blankForm,
  formErrors,
  formFromTask,
  formFromTemplate,
  formSnapshot,
  toTaskInput,
  type FormState,
} from "../formState";
import type {
  OutputChannel,
  RoutineTemplate,
  ScheduledTask,
  TaskKind,
} from "../model";
import { agentOptions } from "../schedule";
import { ScheduleFields } from "./ScheduleFields";

/** Create or edit a routine. A reminder drives no run, so it shows no agent, output or
 *  pre-authorization. */
export function TaskFormModal(props: {
  open: boolean;
  onClose: () => void;
  task: ScheduledTask | null;
  /** Prefills a new routine; nothing is saved until the form is submitted. */
  template?: RoutineTemplate | null;
}): JSX.Element {
  const [form, setForm] = createStore<FormState>(blankForm());
  const patch = (changes: Partial<FormState>): void => {
    setForm((draft) => {
      Object.assign(draft, changes);
    });
  };
  const [opened, setOpened] = createSignal("");
  // A save that answers after the form was reopened leaves the new one alone.
  let opening = 0;
  const scopes = useApprovalScopes();
  const agents = useAgentsSettled();
  const agentChoices = createMemo(() =>
    agentOptions(
      pickableAgents(agents.value() ?? [])
        .map((a) => a.name)
        .filter((name) => name !== "default"),
      props.task?.agentName ?? null,
    ),
  );

  createEffect(
    () => ({ open: props.open, task: props.task, template: props.template }),
    ({ open, task, template }) => {
      if (!open) return;
      opening += 1;
      const next = task
        ? formFromTask(task)
        : template
          ? formFromTemplate(template)
          : blankForm();
      patch(next);
      setOpened(formSnapshot(next));
    },
  );

  const isAgent = () => form.kind === "agent";
  const isEditing = () => props.task !== null;
  const dirty = () => props.open && formSnapshot(form) !== opened();
  const unchanged = () => isEditing() && !dirty();

  function toggleScope(id: string, checked: boolean) {
    const next = new Set(form.scopes);
    if (checked) next.add(id);
    else next.delete(id);
    patch({ scopes: next });
  }

  async function save() {
    if (form.saving || unchanged()) return;
    const errors = formErrors(form);
    patch(errors);
    if (errors.titleError || errors.scheduleError) return;
    const editing = props.task;
    const input = toTaskInput(form);
    const sentFrom = opening;
    patch({ saving: true });
    try {
      const saved = editing
        ? await updateTask(editing.id, input)
        : await createTask(input);
      toast.success(`"${saved.title}" ${editing ? "saved" : "created"}.`);
      if (opening === sentFrom) props.onClose();
    } catch (err) {
      toast.error(
        taskErrorMessage(
          err,
          editing ? "Couldn't save the routine" : "Couldn't create the routine",
        ),
      );
    } finally {
      if (opening === sentFrom) patch({ saving: false });
    }
  }

  return (
    <Modal
      open={props.open}
      onClose={props.onClose}
      onSubmit={() => void save()}
      dirty={dirty()}
      title={isEditing() ? "Edit routine" : "New routine"}
      class="max-w-lg"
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
            leading="check"
            disabled={unchanged()}
            disabledReason="Nothing has changed."
            pending={form.saving}
            onClick={() => void save()}
          >
            Save
          </Button>
        </Row>
      }
    >
      <SavingFields saving={form.saving}>
        <Stack gap={4}>
          <Select
            label="Kind"
            value={form.kind}
            onChange={(v) => patch({ kind: v as TaskKind })}
            disabled={isEditing()}
            hint={
              isEditing()
                ? "Set when the routine is created; it can't change."
                : undefined
            }
            options={[
              { value: "agent", label: "Agent routine" },
              { value: "reminder", label: "Reminder" },
            ]}
          />
          <Stack gap={1}>
            <Input
              label="Title *"
              value={form.title}
              invalid={form.titleError !== ""}
              onInput={(e) => {
                patch({ title: e.currentTarget.value });
                if (e.currentTarget.value.trim()) patch({ titleError: "" });
              }}
              placeholder="Morning digest"
            />
            <Show when={form.titleError}>
              <Text variant="caption" tone="alert">
                {form.titleError}
              </Text>
            </Show>
          </Stack>
          <Textarea
            label={isAgent() ? "Prompt" : "Reminder text"}
            rows={4}
            value={form.prompt}
            onInput={(e) => patch({ prompt: e.currentTarget.value })}
            hint={
              isAgent()
                ? "Each run gets its own thread, told how the previous run ended."
                : "Sent as the notification text, exactly as written."
            }
          />

          <Show when={isAgent()}>
            <Select
              label="Agent"
              value={form.agent}
              onChange={(v) => patch({ agent: v })}
              options={agentChoices()}
              hint={agents.failed() ? "Couldn't load your agents." : undefined}
            />
          </Show>

          <ScheduleFields form={form} patch={patch} />

          <Show when={isAgent()}>
            <Select
              label="Output channel"
              value={form.output}
              onChange={(v) => patch({ output: v as OutputChannel })}
              options={[
                { value: "chat", label: "Thread" },
                { value: "notification", label: "Notification with a summary" },
              ]}
            />

            <Stack gap={2}>
              <Text variant="label" tone="dim">
                Pre-authorized
              </Text>
              <Text variant="caption" tone="dim">
                The tools you tick run without asking. Anything else still waits
                for your approval.
              </Text>
              <Resource
                data={scopes}
                onRetry={refreshApprovalScopes}
                errorMessage="Couldn't load the tools"
                isEmpty={(list) => list.length === 0}
                empty={
                  <Text variant="caption" tone="dim">
                    No tool asks for approval.
                  </Text>
                }
              >
                {(list) => (
                  <Stack gap={2}>
                    <For each={list()}>
                      {(scope) => (
                        <Stack gap={0}>
                          <Checkbox
                            label={scope.name}
                            checked={form.scopes.has(scope.name)}
                            onChange={(checked) =>
                              toggleScope(scope.name, checked)
                            }
                          />
                          <Text variant="caption" tone="dim" class="pl-6">
                            {scope.description}
                          </Text>
                        </Stack>
                      )}
                    </For>
                  </Stack>
                )}
              </Resource>
            </Stack>
          </Show>
        </Stack>
      </SavingFields>
    </Modal>
  );
}
