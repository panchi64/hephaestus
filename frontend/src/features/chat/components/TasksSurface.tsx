import { createMemo, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { EmptyState, Text } from "~/ui";
import type { TaskItem } from "~/lib/stream/events";
import { isLive, type Subagent } from "../data";
import { groupTasks } from "../taskGroups";
import { tasksAt } from "../taskItems";
import { surfaceSpec } from "../viewport/surfaces";
import { SurfaceBody } from "./surfaceChrome";
import { TaskRows } from "./TaskRows";

const TAKES_HOLD = ["wheel", "pointerdown", "keydown", "touchstart"];

/** Keeps the current task in view while the list fills, until the operator takes hold. The
 *  thread's own tasks can arrive after a sub-agent's, and off the page at first. */
function followCurrent(scroller: HTMLElement): void {
  const filling = new ResizeObserver(() => revealCurrent(scroller));
  filling.observe(scroller);
  filling.observe(scroller.firstElementChild!);
  for (const type of TAKES_HOLD)
    scroller.addEventListener(type, () => filling.disconnect(), {
      once: true,
      passive: true,
    });
}

/** Scrolls the list, never the page, to the running or next task when it is out of sight. */
function revealCurrent(scroller: HTMLElement): void {
  const row =
    scroller.querySelector('[data-state="in_progress"]') ??
    scroller.querySelector('[aria-current="step"]');
  if (!row) return;
  const view = scroller.getBoundingClientRect();
  const box = row.getBoundingClientRect();
  if (box.top < view.top || box.bottom > view.bottom)
    scroller.scrollTop += box.top - view.top - view.height / 3;
}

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
      <SurfaceBody ref={followCurrent}>
        {/* Keyed by position: `groupTasks` builds fresh objects on every sub-agent poll. */}
        <For each={groups()} keyed={false}>
          {(group) => (
            <div>
              <Show when={group().label}>
                {(label) => (
                  <Text as="h3" variant="micro" tone="dim" class="py-1">
                    {label()}
                  </Text>
                )}
              </Show>
              <TaskRows items={() => group().items} all />
            </div>
          )}
        </For>
      </SurfaceBody>
    </Show>
  );
}
