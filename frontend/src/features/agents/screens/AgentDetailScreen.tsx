import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  RevisionHistory,
  refreshRevisions,
  revisionsBase,
} from "~/features/revisions";
import { Text, toast } from "~/ui";
import {
  LibraryDetail,
  LibraryDetailResource,
  type LibraryFileSource,
  type LibraryProperty,
} from "~/features/library";
import { failureText } from "~/features/library/model";
import {
  deleteAgentWithConfirm,
  exportAgentWithToast,
  setAgentPublishedWithToast,
} from "../actions";
import {
  getAgentDocument,
  putAgentDocument,
  refreshAgentDetail,
  setAgentModel,
  updateAgent,
  useAgentClassesSettled,
  useAgentDetail,
} from "../data";
import {
  agentDisplayName,
  agentSourceTag,
  callsignSummary,
  classSpec,
  delegationSummary,
  isAwaitingPublish,
  launchedBySummary,
  type Agent,
} from "../model";
import { AgentStateFlags } from "../components/AgentStateFlags";
import { ModelPicker, type ModelChoice } from "../components/ModelPicker";

function list(items: readonly string[]): string {
  return items.length ? items.join(", ") : "—";
}

function metaOf(a: Agent): string {
  const parts: string[] = [a.source === "builtin" ? "built-in" : a.source];
  if (!a.editable) parts.push("read-only");
  if (isAwaitingPublish(a))
    parts.push("drafted by an agent — review before publishing");
  return parts.join(" · ");
}

/** An agent's read view. The agent's file is edited in place, its `class:` included;
 *  the model, which the file does not carry, is picked on the Overview while editing. */
export function AgentDetailScreen(props: {
  id: string;
  onBack: () => void;
  editing?: boolean;
}): JSX.Element {
  const agent = useAgentDetail(() => props.id);
  const classesRead = useAgentClassesSettled();
  const [modelDraft, setModelDraft] = createSignal<ModelChoice | null>(null);

  const choiceOf = (a: Agent): ModelChoice =>
    modelDraft() ?? { endpointId: a.endpointId, model: a.model };
  const modelDirty = (a: Agent): boolean => {
    const d = modelDraft();
    return d !== null && (d.endpointId !== a.endpointId || d.model !== a.model);
  };

  function propertiesOf(a: Agent, editing: boolean): LibraryProperty[] {
    const tree = classesRead.value();
    const cls = classSpec(tree?.classes, a.agentClass);
    return [
      // Read-only even while editing: the agent's file carries `class:`, and one value
      // edited in two places is how they drift.
      {
        label: "Class",
        value: (
          <span>
            {cls?.display ?? a.agentClass}
            <Show when={cls}>
              {(c) => (
                <Text variant="micro" tone="dim" class="ml-2">
                  {c().role}
                </Text>
              )}
            </Show>
          </span>
        ),
      },
      { label: "Callsign", value: callsignSummary(cls) },
      { label: "Launched by", value: launchedBySummary(a) },
      {
        label: "Delegates",
        value: tree ? delegationSummary(a, tree.maxDepth) : "—",
      },
      { label: "Source", value: agentSourceTag(a.source) ?? "USER" },
      {
        label: "Model",
        value:
          editing && a.editable ? (
            <ModelPicker value={choiceOf(a)} onChange={setModelDraft} />
          ) : !a.editable && a.delegable ? (
            // The rest of a read-only agent is its file's; the model is the operator's.
            <ModelPicker
              value={{ endpointId: a.endpointId, model: a.model }}
              onChange={(choice) => void pinModel(a, choice)}
            />
          ) : (
            // An agent nobody launches runs only as a thread's own, on the chat model.
            (a.model ?? (a.delegable ? "Sub-agent model" : "Chat model"))
          ),
      },
      {
        label: "Tools",
        value: a.tools === null ? "Every tool" : list(a.tools),
      },
      { label: "Denied tools", value: list(a.denyTools) },
      { label: "Required tools", value: list(a.required) },
      { label: "Permission ceiling", value: a.permissionCeiling ?? "None" },
      { label: "Folder", value: a.workspace },
    ];
  }

  async function pinModel(a: Agent, choice: ModelChoice): Promise<void> {
    try {
      await setAgentModel(a.id, {
        endpoint_id: choice.endpointId,
        model: choice.model,
      });
    } catch (err) {
      toast.error(failureText("Couldn't set the agent's model", err));
    }
  }

  async function remove(a: Agent): Promise<void> {
    if (await deleteAgentWithConfirm(a)) props.onBack();
  }

  async function saveDocument(a: Agent, text: string): Promise<void> {
    await putAgentDocument(a.id, text);
    refreshRevisions();
  }

  async function saveModel(a: Agent): Promise<boolean> {
    const sent = modelDraft();
    if (sent) {
      await updateAgent(a.id, {
        endpoint_id: sent.endpointId,
        model: sent.model,
      });
    }
    if (modelDraft() !== sent) return false;
    setModelDraft(null);
    return true;
  }

  const filesOf = (a: Agent): LibraryFileSource[] => [
    { path: `${a.name}.md`, load: () => getAgentDocument(a.id) },
  ];

  return (
    <LibraryDetailResource
      data={agent}
      noun="agent"
      nouns="agents"
      icon="agents"
      onBack={props.onBack}
      onRetry={refreshAgentDetail}
    >
      {(a) => (
        <LibraryDetail
          backLabel="Agents"
          onBack={props.onBack}
          icon="agents"
          name={agentDisplayName(a().name)}
          meta={metaOf(a())}
          flags={
            <>
              <AgentStateFlags agent={a()} awaiting />
              <Show when={!a().editable}>
                <Text variant="micro" tone="dim">
                  READ-ONLY
                </Text>
              </Show>
            </>
          }
          published={a().published}
          onTogglePublished={
            a().editable
              ? () =>
                  void setAgentPublishedWithToast(a(), !a().published, false)
              : undefined
          }
          onExport={() => void exportAgentWithToast(a())}
          canEdit={a().editable}
          startEditing={props.editing}
          menuItems={
            a().editable
              ? [
                  {
                    label: a().published ? "Unpublish" : "Publish",
                    icon: "check",
                    onSelect: () =>
                      void setAgentPublishedWithToast(
                        a(),
                        !a().published,
                        true,
                      ),
                  },
                  {
                    label: "Delete",
                    icon: "trash",
                    danger: true,
                    onSelect: () => void remove(a()),
                  },
                ]
              : []
          }
          description={a().description}
          properties={(editing) => propertiesOf(a(), editing)}
          files={filesOf(a())}
          saveFile={(_path, text) => saveDocument(a(), text)}
          history={
            a().editable
              ? (edits) => (
                  <RevisionHistory
                    base={revisionsBase("agents", a().id)}
                    unsaved={edits.dirty()}
                    onRestored={() => {
                      edits.discard();
                      refreshAgentDetail();
                    }}
                  />
                )
              : undefined
          }
          extraDirty={modelDirty(a())}
          saveExtra={() => saveModel(a())}
          resetExtra={() => setModelDraft(null)}
        />
      )}
    </LibraryDetailResource>
  );
}
