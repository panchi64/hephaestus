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
} from "~/ui";
import { SettingsPageHeader } from "~/app/settings-dialog/SettingsPageHeader";
import { relativeTime } from "~/lib/format";
import { failureText } from "~/features/library/model";
import { setWorkflowShownWithToast } from "../actions";
import { deleteWorkflow, refreshWorkflows, useWorkflows } from "../data";
import { workflowStatusFlag, workflowStatusLabel } from "../model";
import { NewWorkflowDialog } from "../components/NewWorkflowDialog";

export function WorkflowsDirectoryScreen(props: {
  /** Open a workflow's editor. Where "open" goes is the caller's business rather than a
   *  route this component hard-codes — inside the settings dialog there is none. */
  onOpen: (id: string) => void;
}): JSX.Element {
  const workflows = useWorkflows();
  const [newOpen, setNewOpen] = createSignal(false);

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
              label: "In menu",
              value: String(items().filter((w) => w.enabled).length),
            },
            {
              label: "Hidden",
              value: String(items().filter((w) => !w.enabled).length),
              tone: "dim",
            },
          ]}
        />
      )}
      panelHeader={
        <div class="flex items-center justify-end gap-3 px-3 pt-3">
          <Row align="center" gap={1}>
            <Text variant="caption" tone="dim">
              Who sees these
            </Text>
            <InfoHint label="Only you. A workflow is reached by typing its name in the composer. Unlike a skill, Talos is never shown the list and can't invoke one on its own." />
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
            "The template is permanently removed and the name stops working in the composer. Hiding it from the menu instead keeps it here.",
          confirmLabel: "Delete",
          tone: "alert",
        }),
        run: (workflow) => deleteWorkflow(workflow.id),
        success: (workflow) => `Deleted "/${workflow.name}"`,
        failure: (err, workflow) =>
          failureText(`Couldn't delete "/${workflow.name}"`, err),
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
          label={`/${workflow.name}`}
          leading="terminal"
          onClick={() => props.onOpen(workflow.id)}
          right={
            <span class="flex shrink-0 items-center gap-3">
              <Show when={workflow.description}>
                <Text variant="caption" tone="dim">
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
                        ? "Hide from menu"
                        : "Show in menu",
                      icon: "check",
                      onSelect: () =>
                        void setWorkflowShownWithToast(
                          workflow,
                          !workflow.enabled,
                        ),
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
