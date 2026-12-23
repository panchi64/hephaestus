import { createEffect, createSignal, createStore, Show } from "solid-js";
import type { Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  EditorShell,
  EmptyState,
  Panel,
  Resource,
  Stack,
  StatusFlag,
  Text,
  Textarea,
  errorText,
  toast,
} from "~/ui";
import { fieldsAfterSave } from "~/lib/createDraft";
import { dateTime } from "~/lib/format";
import { failureText } from "~/features/library/model";
import { setWorkflowShownWithToast } from "../actions";
import {
  refreshWorkflows,
  updateWorkflow,
  useWorkflows,
  workflowErrorField,
} from "../data";
import {
  charCount,
  draftOf,
  hasDraftChanges,
  workflowStatusFlag,
  workflowStatusLabel,
  WORKFLOW_BODY_MAX,
  type Workflow,
  type WorkflowDraft,
} from "../model";
import {
  WorkflowFields,
  type WorkflowFieldErrors,
} from "../components/WorkflowFields";

/** The template in the main column, everything the picker shows in the aside. */
export function WorkflowEditorScreen(props: {
  id: string;
  onBack: () => void;
}): JSX.Element {
  const workflows = useWorkflows();
  return (
    <Resource data={workflows} onRetry={refreshWorkflows}>
      {(list) => (
        <WorkflowEditor id={props.id} workflows={list} onBack={props.onBack} />
      )}
    </Resource>
  );
}

function WorkflowEditor(props: {
  id: string;
  workflows: Accessor<Workflow[]>;
  onBack: () => void;
}): JSX.Element {
  const workflow = (): Workflow | undefined =>
    props.workflows().find((w) => w.id === props.id);

  const [draft, setDraft] = createStore<WorkflowDraft>({
    name: "",
    title: "",
    description: "",
    argumentHint: "",
    body: "",
  });
  /** What the backend holds; null until the draft is seeded from it. */
  const [stored, setStored] = createSignal<WorkflowDraft | null>(null);
  const [errors, setErrors] = createSignal<WorkflowFieldErrors>({});
  // One object per save, so each save restarts the countdown.
  const [savedMark, setSavedMark] = createSignal<object | null>(null);
  const showSaved = () => savedMark() !== null;
  const [busy, setBusy] = createSignal(false);

  createEffect(savedMark, (mark) => {
    if (!mark) return;
    const id = setTimeout(() => setSavedMark(null), 2000);
    return () => clearTimeout(id);
  });

  createEffect(
    () => (stored() ? undefined : workflow()),
    (w) => {
      if (!w) return;
      const init = draftOf(w);
      setDraft(() => init);
      setStored(init);
    },
  );

  const isDirty = () => hasDraftChanges(draft, stored());

  async function handleSave(): Promise<void> {
    if (!isDirty() || busy()) return;
    setBusy(true);
    setErrors({});
    const sent: WorkflowDraft = {
      name: draft.name,
      title: draft.title,
      description: draft.description,
      argumentHint: draft.argumentHint,
      body: draft.body,
    };
    try {
      const saved = await updateWorkflow(props.id, sent);
      // From what came back: the backend normalises the name.
      const next = draftOf(saved);
      setDraft((d) => fieldsAfterSave(d, sent, next));
      setStored(next);
      setSavedMark({});
      toast.success("Workflow saved");
    } catch (err) {
      const field = workflowErrorField(err);
      if (
        field === "name" ||
        field === "title" ||
        field === "description" ||
        field === "argument hint" ||
        field === "body"
      ) {
        setErrors({ [field]: errorText(err) });
      } else {
        toast.error(failureText("Couldn't save the workflow", err));
      }
    } finally {
      setBusy(false);
    }
  }

  function toggleShown(): void {
    const current = workflow();
    if (current) void setWorkflowShownWithToast(current, !current.enabled);
  }

  const toolsPanel = () => (
    <>
      <Panel label="Details">
        <WorkflowFields
          name={draft.name}
          title={draft.title}
          description={draft.description}
          argumentHint={draft.argumentHint}
          onNameInput={(v) =>
            setDraft((d) => {
              d.name = v;
            })
          }
          onTitleInput={(v) =>
            setDraft((d) => {
              d.title = v;
            })
          }
          onDescriptionInput={(v) =>
            setDraft((d) => {
              d.description = v;
            })
          }
          onArgumentHintInput={(v) =>
            setDraft((d) => {
              d.argumentHint = v;
            })
          }
          errors={errors()}
          disabled={busy()}
        />
      </Panel>

      <Panel label="Actions">
        <Button
          variant="default"
          size="sm"
          leading="check"
          block
          onClick={toggleShown}
        >
          {workflow()?.enabled ? "Hide from menu" : "Show in menu"}
        </Button>
      </Panel>
    </>
  );

  return (
    <Show
      when={workflow()}
      fallback={
        <EmptyState
          icon="terminal"
          message="That workflow wasn't found"
          hint="It may have been deleted."
          action={
            <Button
              variant="default"
              leading="chevron-left"
              onClick={props.onBack}
            >
              Back to workflows
            </Button>
          }
        />
      }
    >
      {(w) => (
        <EditorShell
          onBack={props.onBack}
          backLabel="Back to workflows"
          title={draft.name ? `/${draft.name}` : "—"}
          dirty={isDirty()}
          meta={
            <Text variant="micro" tone="dim">
              {charCount(draft.body, WORKFLOW_BODY_MAX)} · UPDATED{" "}
              {dateTime(w().updatedAt)}
            </Text>
          }
          status={
            <StatusFlag status={workflowStatusFlag(w().enabled)}>
              {workflowStatusLabel(w().enabled)}
            </StatusFlag>
          }
          actions={
            <Button
              variant={showSaved() && !isDirty() ? "default" : "primary"}
              leading={showSaved() && !isDirty() ? "check" : "download"}
              size="sm"
              disabled={!isDirty() || busy()}
              onClick={() => void handleSave()}
            >
              {showSaved() && !isDirty() ? "Saved" : "Save"}
            </Button>
          }
          aside={toolsPanel}
        >
          <Stack gap={2} class="h-full">
            <Text variant="caption" tone="dim">
              This goes in front of the model for the turn it is invoked on, and
              is not kept in the thread afterwards, so editing it changes what
              the next invocation does rather than rewriting history.
            </Text>
            <Textarea
              value={draft.body}
              onInput={(e) =>
                setDraft((d) => {
                  d.body = e.currentTarget.value;
                })
              }
              rows={28}
              class="h-full w-full resize-none font-mono text-body"
            />
          </Stack>
        </EditorShell>
      )}
    </Show>
  );
}
