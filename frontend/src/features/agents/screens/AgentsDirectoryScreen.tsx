import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { StatusFlag, toast } from "~/ui";
import { compareByName, LibraryDirectory } from "~/features/library";
import { failureText } from "~/features/library/model";
import {
  deleteAgentWithConfirm,
  exportAgentWithToast,
  setAgentPublishedWithToast,
} from "../actions";
import {
  importAgent,
  refreshAgents,
  useAgentClassesSettled,
  useAgents,
  useAgentsSettled,
} from "../data";
import {
  agentDisplayName,
  agentHierarchy,
  compareAgentsBySource,
  agentSourceTag,
  isAwaitingPublish,
  type Agent,
} from "../model";
import { AgentDraftsSection } from "../components/AgentDraftsSection";
import { AgentStateFlags } from "../components/AgentStateFlags";
import { NewAgentDialog } from "../components/NewAgentDialog";

export function AgentsDirectoryScreen(props: {
  onOpen: (id: string) => void;
  /** Open an agent straight into editing. */
  onEdit: (id: string) => void;
}): JSX.Element {
  const agents = useAgents();
  const agentsRead = useAgentsSettled();
  const classesRead = useAgentClassesSettled();
  // Until the class table arrives (or if it can't), the list stays flat rather than
  // filing every agent under an unknown class.
  const grouping = () => {
    const table = classesRead.value()?.classes;
    return table
      ? (visible: Agent[]) => agentHierarchy(visible, table)
      : undefined;
  };
  const [newOpen, setNewOpen] = createSignal(false);
  const [importing, setImporting] = createSignal(false);

  async function handleImport(file: File | undefined): Promise<void> {
    if (!file || importing()) return;
    setImporting(true);
    try {
      const agent = await importAgent(file);
      toast.success(`Imported "${agent.name}" as a draft`, {
        action: {
          label: "Open",
          onClick: () => props.onOpen(agent.id),
          outlivesLock: true,
        },
      });
    } catch (err) {
      toast.error(failureText("Couldn't import the agent file", err));
    } finally {
      setImporting(false);
    }
  }

  const awaiting = () =>
    (agentsRead.value() ?? []).filter(isAwaitingPublish).length;

  return (
    <LibraryDirectory
      section="agents"
      noun="agent"
      nouns="agents"
      icon="agents"
      items={agents()}
      onRetry={refreshAgents}
      sorts={{
        name: {
          label: "Name",
          compare: (a, b) =>
            compareByName(
              { name: agentDisplayName(a.name) },
              { name: agentDisplayName(b.name) },
            ),
        },
        source: { label: "Source", compare: compareAgentsBySource },
      }}
      groups={grouping()}
      initialSort="name"
      initialDir="asc"
      bandExtra={[
        {
          label: "Awaiting you",
          value: String(awaiting()),
          tone: awaiting() > 0 ? "bright" : "dim",
        },
      ]}
      importHint="Accepts an agent file (.md) — a name and description in frontmatter, with the instructions as the body. It lands as a draft."
      draftHint="A draft is not offered to threads. Publishing is what lets a thread run as the agent — imported files and agent-drafted agents always land as drafts so you can read them first."
      importAccept=".md"
      importing={importing()}
      onImport={(file) => void handleImport(file)}
      onNew={() => setNewOpen(true)}
      onOpen={(agent) => props.onOpen(agent.id)}
      emptyCreateHint="Create an agent or import an agent file."
      rowLabel={(agent) => agentDisplayName(agent.name)}
      rowRight={(agent) => (
        <>
          <Show when={agentSourceTag(agent.source)}>
            {(tag) => <StatusFlag status="idle">{tag()}</StatusFlag>}
          </Show>
          <AgentStateFlags agent={agent} />
        </>
      )}
      menuItems={(agent) =>
        agent.editable
          ? [
              {
                label: "Edit",
                icon: "edit",
                onSelect: () => props.onEdit(agent.id),
              },
              {
                label: "Export",
                icon: "download",
                onSelect: () => void exportAgentWithToast(agent),
              },
              {
                label: agent.published ? "Unpublish" : "Publish",
                icon: "check",
                onSelect: () =>
                  void setAgentPublishedWithToast(
                    agent,
                    !agent.published,
                    true,
                  ),
              },
              {
                label: "Delete",
                icon: "trash",
                danger: true,
                onSelect: () => void deleteAgentWithConfirm(agent),
              },
            ]
          : [
              {
                label: "Open",
                icon: "eye",
                onSelect: () => props.onOpen(agent.id),
              },
              {
                label: "Export",
                icon: "download",
                onSelect: () => void exportAgentWithToast(agent),
              },
            ]
      }
    >
      <NewAgentDialog
        open={newOpen()}
        onClose={() => setNewOpen(false)}
        onCreated={(id) => {
          setNewOpen(false);
          props.onEdit(id);
        }}
      />
      <AgentDraftsSection />
    </LibraryDirectory>
  );
}
