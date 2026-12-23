import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Icon,
  Menu,
  StatusFlag,
  Text,
  TickStrip,
  Toggle,
  type MenuItem,
} from "~/ui";
import { relativeTime } from "~/lib/format";
import { deleteRoutine, runRoutineNow, setRoutineEnabled } from "../actions";
import type { ScheduledTask, TaskKind } from "../model";
import { runTicks, runTicksLabel } from "../runTicks";
import { humanizeSchedule, isDraft } from "../schedule";
import { RoutineDetail } from "./RoutineDetail";

const KIND: Record<TaskKind, { icon: "chat" | "bell"; label: string }> = {
  agent: { icon: "chat", label: "Agent" },
  reminder: { icon: "bell", label: "Reminder" },
};

/** One routine: when it runs, how its latest runs went and when the next is. The rest is
 *  behind its name, and what can be done to it is in its menu. */
export function RoutineRow(props: {
  task: ScheduledTask;
  expanded: boolean;
  onToggleExpand: () => void;
  onEdit: () => void;
}): JSX.Element {
  const kind = () => KIND[props.task.kind];
  const schedule = () => humanizeSchedule(props.task.schedule);
  const next = (): string | undefined => {
    if (isDraft(props.task)) return undefined;
    // In capitals, like the times it stands among.
    if (!props.task.enabled) return "OFF";
    const [at] = props.task.upcoming;
    return at && relativeTime(at);
  };
  const actions = (): MenuItem[] => [
    {
      label: "Run now",
      icon: "play",
      disabled: isDraft(props.task) || !props.task.enabled,
      hint: isDraft(props.task)
        ? "Approve this draft first."
        : "Turn the routine on first.",
      onSelect: () => void runRoutineNow(props.task),
    },
    { label: "Edit", icon: "edit", onSelect: () => props.onEdit() },
    {
      label: "Delete",
      icon: "trash",
      danger: true,
      separated: true,
      onSelect: () => void deleteRoutine(props.task),
    },
  ];
  const Runs = (slot: { class: string }): JSX.Element => (
    <span class={slot.class}>
      <Show when={props.task.recentRuns.length > 0}>
        <TickStrip
          shape="square"
          ticks={runTicks(props.task.recentRuns)}
          aria-label={runTicksLabel(props.task.recentRuns)}
        />
      </Show>
    </span>
  );

  return (
    <div>
      <div
        class={[
          "flex cursor-pointer items-center gap-3 px-3 py-2 transition-colors hover:bg-raised",
          { "bg-raised": props.expanded },
        ]}
        onClick={() => props.onToggleExpand()}
      >
        <span title={kind().label} class="flex shrink-0">
          <Icon
            name={kind().icon}
            size={14}
            class={props.task.enabled ? "text-bright" : "text-dim"}
          />
          <span class="sr-only">{kind().label}</span>
        </span>
        <div class="flex min-w-0 flex-1 flex-col gap-0.5">
          <div class="flex min-w-0 items-center gap-2">
            {/* Its click reaches the row, which does the opening. */}
            <button
              type="button"
              aria-expanded={props.expanded ? "true" : "false"}
              class="min-w-0"
            >
              <Text
                variant="label"
                tone={props.task.enabled ? "bright" : "dim"}
                class="block truncate"
              >
                {props.task.title}
              </Text>
            </button>
            <Show when={isDraft(props.task)}>
              <StatusFlag class="shrink-0">Draft</StatusFlag>
            </Show>
          </div>
          <div class="flex flex-wrap items-center gap-x-3 gap-y-1 @3xl:hidden">
            <Text variant="micro" tone="dim">
              {schedule()}
            </Text>
            <Runs class="flex" />
          </div>
        </div>
        <Text
          variant="micro"
          tone="dim"
          class="hidden min-w-0 flex-1 truncate @3xl:block"
        >
          {schedule()}
        </Text>
        <Runs class="hidden w-26 shrink-0 @3xl:block" />
        <Text variant="micro" tone="dim" class="shrink-0 text-right @3xl:w-20">
          {next()}
        </Text>
        <div
          class="flex shrink-0 items-center gap-2"
          onClick={(e) => e.stopPropagation()}
        >
          <span
            title={props.task.enabled ? "Turn off" : "Turn on"}
            class="flex"
          >
            <Toggle
              aria-label={`${props.task.title} is on`}
              checked={props.task.enabled}
              disabled={isDraft(props.task)}
              onChange={(on) => void setRoutineEnabled(props.task, on)}
            />
          </span>
          <Menu
            trigger={
              <span class="px-1 text-dim hover:text-bright">
                <Icon name="more" size={14} />
                <span class="sr-only">Actions for {props.task.title}</span>
              </span>
            }
            items={actions()}
          />
        </div>
      </div>

      <Show when={props.expanded}>
        <RoutineDetail task={props.task} />
      </Show>
    </div>
  );
}
