/**
 * Whose task list is whose, when a thread is not the only one working.
 *
 * Grouped rather than merged: two agents' steps in one sequence read as a single plan
 * whose order makes no sense.
 */

import type { TaskItem } from "~/lib/stream/events";
import { subagentName } from "./data/subagents";

export interface TaskGroup {
  /** The sub-agent whose list this is, or null for the thread's own, which needs none. */
  label: string | null;
  items: TaskItem[];
}

export interface TaskDelegate {
  handle: string;
  callsign?: string;
  tasks: TaskItem[];
}

/** The thread's own tasks, then one group per sub-agent that has written any, in the
 *  order they arrive. */
export function groupTasks(
  own: readonly TaskItem[],
  delegates: readonly TaskDelegate[],
): TaskGroup[] {
  const groups: TaskGroup[] = [];
  if (own.length > 0) groups.push({ label: null, items: [...own] });
  for (const delegate of delegates)
    if (delegate.tasks.length > 0)
      groups.push({
        label: subagentName(delegate),
        items: [...delegate.tasks],
      });
  return groups;
}

/** Every task on screen, whoever wrote it: what the tab's done/total counts. */
export function flattenGroups(groups: readonly TaskGroup[]): TaskItem[] {
  return groups.flatMap((g) => g.items);
}
