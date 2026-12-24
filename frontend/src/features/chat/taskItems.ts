import type { TaskItem } from "~/lib/stream";
import type { Tick, TickState } from "~/ui";

/** The task list's headline numbers. Cancelled tasks leave the denominator: the question
 *  the count answers is "how much is left to do", and a cancelled task is not. */
export function taskSummary(items: TaskItem[]): {
  done: number;
  total: number;
  active: TaskItem | undefined;
} {
  return {
    done: items.filter((i) => i.status === "completed").length,
    total: items.filter((i) => i.status !== "cancelled").length,
    active: items.find((i) => i.status === "in_progress"),
  };
}

const TASK_TICK: Record<TaskItem["status"], TickState> = {
  completed: "done",
  in_progress: "live",
  pending: "todo",
  blocked: "failed",
  cancelled: "passed",
};

/** The most tasks drawn as marks. Past it, `done/total` says it better. */
export const MARKED_TASKS = 8;

/** One mark per task that `taskSummary` counts. */
export function taskTicks(items: TaskItem[]): Tick[] {
  return items
    .filter((item) => item.status !== "cancelled")
    .map((item) => ({ state: TASK_TICK[item.status], label: taskLabel(item) }));
}

/** The list as it stands once nothing is working through it: a task its agent left marked as
 *  running is one still to do. */
export function tasksAt(items: TaskItem[], live: boolean): TaskItem[] {
  if (live) return items;
  return items.map((item) =>
    item.status === "in_progress" ? { ...item, status: "pending" } : item,
  );
}

/** The harness stores an unset `active_form` as `""`, so a blank one falls back to the
 *  task's content. */
export function taskLabel(item: TaskItem): string {
  const running = item.status === "in_progress" && item.active_form?.trim();
  return running || item.content;
}
