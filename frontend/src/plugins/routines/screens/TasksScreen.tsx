import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { createSettled } from "~/lib/settled";
import {
  ASSET_IDS,
  Button,
  EmptyState,
  InstrumentBand,
  PageHeader,
  Panel,
  Resource,
  Stack,
  Text,
  type BandCell,
} from "~/ui";
import { DraftsPanel } from "~/features/library";
import {
  discardRoutineDraft,
  publishRoutineDraft,
  refreshRoutineDrafts,
  refreshRoutineTemplates,
  refreshTasks,
  taskErrorMessage,
  useRoutineDrafts,
  useRoutineTemplates,
  useScheduledTasks,
} from "../data";
import { RoutineRow } from "../components/RoutineRow";
import { TaskFormModal } from "../components/TaskFormModal";
import { agentLabel, humanizeSchedule, isDraft } from "../schedule";
import type { RoutineTemplate, ScheduledTask } from "../model";

function counts(tasks: ScheduledTask[]): BandCell[] {
  const drafts = tasks.filter(isDraft).length;
  const disabled = tasks.filter((t) => !t.enabled && !isDraft(t)).length;
  return [
    { label: "Total", value: String(tasks.length) },
    {
      label: "Drafts",
      value: String(drafts),
      tone: drafts > 0 ? "bright" : "dim",
    },
    { label: "Enabled", value: String(tasks.length - drafts - disabled) },
    {
      label: "Disabled",
      value: String(disabled),
      tone: disabled > 0 ? "bright" : "dim",
    },
    {
      label: "Webhooks",
      value: String(tasks.filter((t) => t.schedule.type === "webhook").length),
    },
  ];
}

export function TasksScreen(): JSX.Element {
  const tasks = useScheduledTasks();
  const listing = createSettled(tasks);
  const templates = useRoutineTemplates();
  const drafts = useRoutineDrafts();
  /** The list once it has been read; a failed read counts nothing. */
  const loaded = () => (listing.failed() ? undefined : listing.value());

  const [expandedId, setExpandedId] = createSignal<string | null>(null);
  const [formOpen, setFormOpen] = createSignal(false);
  const [editing, setEditing] = createSignal<ScheduledTask | null>(null);
  const [template, setTemplate] = createSignal<RoutineTemplate | null>(null);

  function openForm(
    task: ScheduledTask | null,
    from: RoutineTemplate | null = null,
  ) {
    setEditing(task);
    setTemplate(from);
    setFormOpen(true);
  }

  return (
    <Stack gap={6}>
      <PageHeader
        title="Routines"
        subtitle="Prompts and reminders that run on a schedule. Each prompt run gets its own thread."
        assetId={ASSET_IDS.routines}
        actions={
          <Button
            variant="primary"
            leading="plus"
            onClick={() => openForm(null)}
          >
            New routine
          </Button>
        }
      />

      <Show when={loaded()}>
        {(list) => (
          <>
            <InstrumentBand items={counts(list())} />

            <Resource
              data={drafts}
              onRetry={refreshRoutineDrafts}
              errorMessage="Couldn't load the drafts"
              loading={<></>}
            >
              {(rows) => (
                <DraftsPanel
                  noun="routine"
                  kind="tasks"
                  drafts={rows()}
                  publish={(draft, digest) =>
                    publishRoutineDraft(draft.name, digest)
                  }
                  discard={(draft) => discardRoutineDraft(draft.name)}
                  errorMessage={taskErrorMessage}
                />
              )}
            </Resource>

            <Resource
              data={templates}
              onRetry={refreshRoutineTemplates}
              errorMessage="Couldn't load the plugin routines"
              loading={<></>}
              isEmpty={(rows) => rows.length === 0}
              empty={<></>}
            >
              {(rows) => (
                <Panel label="From a plugin" flush>
                  <For each={rows()}>
                    {(t) => (
                      <div class="flex items-center gap-3 px-3 py-2">
                        <Stack gap={0} class="min-w-0 flex-1">
                          <Text variant="label" tone="bright" class="truncate">
                            {t.title}
                          </Text>
                          <Text variant="micro" tone="dim" class="truncate">
                            {t.plugin} · {humanizeSchedule(t.schedule)} ·{" "}
                            {agentLabel(t.agentName)}
                          </Text>
                        </Stack>
                        <Button
                          variant="default"
                          size="sm"
                          onClick={() => openForm(null, t)}
                        >
                          Use
                        </Button>
                      </div>
                    )}
                  </For>
                </Panel>
              )}
            </Resource>
          </>
        )}
      </Show>

      <Resource
        data={tasks}
        onRetry={refreshTasks}
        errorMessage="Couldn't load your routines"
        isEmpty={(list) => list.length === 0}
        empty={
          <EmptyState
            message="No routines yet"
            hint="A routine is a prompt or reminder that runs on a schedule, or when its webhook is called."
            action={<Button onClick={() => openForm(null)}>New routine</Button>}
          />
        }
      >
        {(list) => (
          <Panel flush class="@container">
            <For each={list()} keyed={(task) => task.id}>
              {(task) => (
                <RoutineRow
                  task={task()}
                  expanded={expandedId() === task().id}
                  onToggleExpand={() =>
                    setExpandedId(expandedId() === task().id ? null : task().id)
                  }
                  onEdit={() => openForm(task())}
                />
              )}
            </For>
          </Panel>
        )}
      </Resource>

      <TaskFormModal
        open={formOpen()}
        onClose={() => setFormOpen(false)}
        task={editing()}
        template={template()}
      />
    </Stack>
  );
}
