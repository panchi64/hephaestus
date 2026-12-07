import { createSignal, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  DirectoryScreen,
  Icon,
  InfoHint,
  InstrumentBand,
  ListRow,
  Menu,
  Row,
  StatusFlag,
  Text,
  toast,
} from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { relativeTime } from "~/lib/format";
import {
  deleteWorkflow,
  refreshWorkflows,
  updateWorkflow,
  useWorkflows,
  workflowErrorMessage,
} from "../data";
import {
  workflowStatusFlag,
  workflowStatusLabel,
  type Workflow,
} from "../model";
import { NewWorkflowDialog } from "../components/NewWorkflowDialog";

export function WorkflowsDirectoryScreen(props: {
  /** Open a workflow's editor. Where "open" goes is the caller's business rather than a
   *  route this component hard-codes — inside the settings dialog there is none. */
  onOpen: (id: string) => void;
}): JSX.Element {
  const workflows = useWorkflows();
  const [newOpen, setNewOpen] = createSignal(false);

  async function handleEnabledToggle(workflow: Workflow): Promise<void> {
    const next = !workflow.enabled;
    try {
      await updateWorkflow(workflow.id, { enabled: next });
    } catch (err) {
      toast.error(
        workflowErrorMessage(
          err,
          `Could not turn "/${workflow.name}" ${next ? "on" : "off"}`,
        ),
      );
      return;
    }
    toast.success(
      next
        ? `"/${workflow.name}" is in the menu again.`
        : `"/${workflow.name}" is out of the menu — still here, not offered.`,
      {
        action: {
          label: "Undo",
          onClick: () => {
            updateWorkflow(workflow.id, { enabled: !next }).catch(() =>
              toast.error("Could not undo"),
            );
          },
        },
      },
    );
  }

  return (
    <DirectoryScreen
      header={
        <SettingsPageHeader
          section="workflows"
          actions={
            <Button
              variant="primary"
              leading="plus"
              onClick={() => setNewOpen(true)}
            >
              New workflow
            </Button>
          }
        />
      }
      items={workflows}
      onRetry={refreshWorkflows}
      band={(items) => (
        <InstrumentBand
          items={[
            { label: "Total", value: String(items().length) },
            {
              label: "In the menu",
              value: String(items().filter((w) => w.enabled).length),
            },
            {
              label: "Off",
              value: String(items().filter((w) => !w.enabled).length),
              tone: "dim",
            },
          ]}
        />
      )}
      panelHeader={
        <div class="flex items-center justify-end gap-3 px-3 pt-3">
          <Row align="center" gap={1}>
            <Text variant="micro" tone="dim">
              Who sees these
            </Text>
            <InfoHint label="Only you. A workflow is reached by typing its name in the composer — unlike a skill, the agent is never shown the list and cannot invoke one on its own." />
          </Row>
        </div>
      }
      searchPlaceholder="Search by name or description…"
      search={(w) => `${w.name} ${w.title} ${w.description}`}
      sorts={{
        recent: {
          label: "Newest",
          compare: (a, b) => a.updatedAt.localeCompare(b.updatedAt),
        },
        name: {
          label: "Name",
          compare: (a, b) => a.name.localeCompare(b.name),
        },
      }}
      initialSort="recent"
      initialDir="desc"
      empty={{
        icon: "terminal",
        message: "No workflows",
        hint: "Save a prompt you write often, and reach it by typing its name.",
      }}
      noMatch={{ hint: "No workflows match your search." }}
      remove={{
        confirm: (workflow) => ({
          title: `Delete "/${workflow.name}"?`,
          detail:
            "The template is permanently removed and the name stops working in the composer. Turning it off instead keeps it here.",
          confirmLabel: "Delete",
          tone: "alert",
        }),
        run: (workflow) => deleteWorkflow(workflow.id),
        success: (workflow) => `Deleted "/${workflow.name}"`,
        failure: (err, workflow) =>
          workflowErrorMessage(err, `Could not delete "/${workflow.name}"`),
      }}
      dialogs={
        <NewWorkflowDialog
          open={newOpen()}
          onClose={() => setNewOpen(false)}
          onCreated={(id) => {
            setNewOpen(false);
            props.onOpen(id);
          }}
        />
      }
    >
      {(workflow, actions) => (
        <ListRow
          // The slash is part of what the operator is looking at: this row is a
          // thing they type, not a record they own.
          label={`/${workflow.name}`}
          leading="terminal"
          onClick={() => props.onOpen(workflow.id)}
          right={
            <span class="flex shrink-0 items-center gap-3">
              <Show when={workflow.description}>
                <Text variant="micro" tone="dim">
                  {workflow.description}
                </Text>
              </Show>
              <StatusFlag status={workflowStatusFlag(workflow.enabled)}>
                {workflowStatusLabel(workflow.enabled)}
              </StatusFlag>
              <Text variant="micro" tone="dim">
                {relativeTime(workflow.updatedAt)}
              </Text>
              {/* Stop row navigation when interacting with the menu. */}
              <span
                onClick={(e) => {
                  e.preventDefault();
                  e.stopPropagation();
                }}
              >
                <Menu
                  trigger={
                    <span class="px-1 text-dim hover:text-bright">
                      <Icon name="more" size={14} />
                    </span>
                  }
                  items={[
                    {
                      label: "Edit",
                      icon: "edit",
                      onSelect: () => props.onOpen(workflow.id),
                    },
                    {
                      label: workflow.enabled
                        ? "Take out of the menu"
                        : "Put back in the menu",
                      icon: "check",
                      onSelect: () => void handleEnabledToggle(workflow),
                    },
                    {
                      label: "Delete",
                      icon: "trash",
                      danger: true,
                      onSelect: () => actions.remove(workflow),
                    },
                  ]}
                />
              </span>
            </span>
          }
        />
      )}
    </DirectoryScreen>
  );
}
