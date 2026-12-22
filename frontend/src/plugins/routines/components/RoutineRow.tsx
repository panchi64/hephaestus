import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, Icon, Stack, StatusFlag, Text, Toggle, cx } from "~/ui";
import { relativeTime } from "~/lib/format";
import { deleteRoutine, runRoutineNow, setRoutineEnabled } from "../actions";
import type { ScheduledTask, TaskKind } from "../model";
import { agentLabel, humanizeSchedule, isDraft } from "../schedule";
import { OUTPUT_LABEL, RoutineDetail } from "./RoutineDetail";

const KIND_ICON: Record<TaskKind, "chat" | "bell"> = {
  agent: "chat",
  reminder: "bell",
};

const KIND_LABEL: Record<TaskKind, string> = {
  agent: "Agent",
  reminder: "Reminder",
};

export function RoutineRow(props: {
  task: ScheduledTask;
  expanded: boolean;
  onToggleExpand: () => void;
  onEdit: () => void;
}): JSX.Element {
  const isAgent = () => props.task.kind === "agent";
  const offReason = () =>
    isDraft(props.task)
      ? "Approve this draft first."
      : "Turn the routine on first.";

  return (
    <div>
      <div
        class={[
          "flex cursor-pointer flex-wrap items-center gap-3 px-3 py-2 transition-colors hover:bg-raised",
          { "bg-raised": props.expanded },
        ]}
        onClick={() => props.onToggleExpand()}
      >
        <div class="flex min-w-0 flex-[1_1_14rem] items-center gap-3">
          <Icon
            name={KIND_ICON[props.task.kind]}
            size={14}
            class={cx(
              "shrink-0",
              props.task.enabled ? "text-bright" : "text-dim",
            )}
          />
          <StatusFlag class="shrink-0">
            {isDraft(props.task) ? "Draft" : KIND_LABEL[props.task.kind]}
          </StatusFlag>
          <Stack gap={0} class="min-w-0">
            <Text
              variant="label"
              tone={props.task.enabled ? "bright" : "dim"}
              class="truncate"
            >
              {props.task.title}
            </Text>
            <Text variant="micro" tone="dim" class="truncate @3xl:hidden">
              {humanizeSchedule(props.task.schedule)}
            </Text>
          </Stack>
        </div>
        <div class="hidden items-center gap-4 @3xl:flex">
          <Text variant="micro" tone="dim">
            {humanizeSchedule(props.task.schedule)}
          </Text>
          <Show when={isAgent()}>
            <Text variant="micro" tone="dim">
              {agentLabel(props.task.agentName)}
            </Text>
          </Show>
          <Show when={props.task.upcoming[0]}>
            {(next) => (
              <Text variant="micro" tone="dim">
                {relativeTime(next())}
              </Text>
            )}
          </Show>
          <Show when={isAgent()}>
            <StatusFlag status={props.task.enabled ? "nominal" : "idle"}>
              {OUTPUT_LABEL[props.task.output]}
            </StatusFlag>
          </Show>
        </div>
        <div
          class="ml-auto flex items-center gap-2"
          onClick={(e) => e.stopPropagation()}
        >
          <Button
            variant="ghost"
            size="sm"
            leading="play"
            disabled={isDraft(props.task) || !props.task.enabled}
            disabledReason={offReason()}
            onClick={() => void runRoutineNow(props.task)}
          >
            Run now
          </Button>
          <span title={props.task.enabled ? "Turn off" : "Turn on"}>
            <Toggle
              aria-label={`${props.task.title} is on`}
              checked={props.task.enabled}
              disabled={isDraft(props.task)}
              onChange={(on) => void setRoutineEnabled(props.task, on)}
            />
          </span>
          <Button
            variant="ghost"
            size="sm"
            leading="edit"
            aria-label={`Edit ${props.task.title}`}
            title="Edit"
            onClick={() => props.onEdit()}
          />
          <Button
            variant="ghost"
            size="sm"
            leading="trash"
            aria-label={`Delete ${props.task.title}`}
            title="Delete"
            onClick={() => void deleteRoutine(props.task)}
          />
          <Button
            variant="ghost"
            size="sm"
            leading={props.expanded ? "chevron-down" : "chevron-right"}
            aria-label={`Details of ${props.task.title}`}
            aria-expanded={props.expanded ? "true" : "false"}
            onClick={() => props.onToggleExpand()}
          />
        </div>
      </div>

      <Show when={props.expanded}>
        <RoutineDetail task={props.task} />
      </Show>
    </div>
  );
}
