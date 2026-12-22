import { createMemo, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { EmptyState, ListGroupHeader } from "~/ui";
import type { TaskItem } from "~/lib/stream/events";
import { isLive, type Subagent } from "../data";
import { groupTasks } from "../taskGroups";
import { tasksAt } from "../taskItems";
import { surfaceSpec } from "../viewport/surfaces";
import { TaskRows } from "./TaskRows";

/** The thread's task list, and each sub-agent's own under its name (`groupTasks`). */
export function TasksSurface(props: {
  items: () => TaskItem[];
  subagents: () => Subagent[];
  /** The thread's own turn is running. */
  live: boolean;
  speaker: string;
}): JSX.Element {
  const groups = createMemo(() =>
    groupTasks(
      tasksAt(props.items(), props.live),
      props.subagents().map((agent) => ({
        ...agent,
        tasks: tasksAt(agent.tasks, isLive(agent)),
      })),
    ),
  );
  return (
    <Show
      when={groups().some((g) => g.items.length > 0)}
      fallback={
        <EmptyState
          icon={surfaceSpec("tasks").icon}
          message="No tasks yet"
          hint={`The task list ${props.speaker} keeps for this thread appears here.`}
        />
      }
    >
      <div class="h-full min-h-0 overflow-y-auto px-3 pt-1 pb-2">
        {/* Keyed by position: `groupTasks` builds fresh objects on every sub-agent poll. */}
        <For each={groups()} keyed={false}>
          {(group) => (
            <>
              <Show when={group().label}>
                {(label) => <ListGroupHeader label={label()} />}
              </Show>
              <TaskRows items={() => group().items} all />
            </>
          )}
        </For>
      </div>
    </Show>
  );
}
