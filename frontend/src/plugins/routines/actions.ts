/** What a routine's row does, each with its confirmation and toast. */
import { confirmThen, toast } from "~/ui";
import {
  approveTask,
  deleteTask,
  rotateWebhook,
  runTaskNow,
  taskErrorMessage,
  updateTask,
} from "./data";
import type { ScheduledTask } from "./model";

export async function approveRoutine(task: ScheduledTask): Promise<void> {
  try {
    await approveTask(task.id);
    toast.success(`"${task.title}" approved.`);
  } catch (err) {
    toast.error(taskErrorMessage(err, "Couldn't approve the routine"));
  }
}

/** Saves at once and stays silent; the toggle follows what the server holds. */
export async function setRoutineEnabled(
  task: ScheduledTask,
  enabled: boolean,
): Promise<void> {
  try {
    await updateTask(task.id, { enabled });
  } catch (err) {
    toast.error(
      taskErrorMessage(
        err,
        enabled
          ? "Couldn't turn the routine on"
          : "Couldn't turn the routine off",
      ),
    );
  }
}

export async function runRoutineNow(task: ScheduledTask): Promise<void> {
  try {
    await runTaskNow(task.id);
    toast.success(`"${task.title}" queued to run now.`);
  } catch (err) {
    toast.error(taskErrorMessage(err, "Couldn't run the routine"));
  }
}

export function deleteRoutine(task: ScheduledTask): Promise<boolean> {
  return confirmThen({
    title: `Delete "${task.title}"?`,
    detail:
      "The routine and its run history are deleted. Threads its runs opened stay. This can't be undone.",
    confirmLabel: "Delete",
    tone: "alert",
    run: () => deleteTask(task.id),
    success: `"${task.title}" deleted.`,
    failure: (err) => taskErrorMessage(err, "Couldn't delete the routine"),
  });
}

export function rotateRoutineWebhook(task: ScheduledTask): Promise<boolean> {
  return confirmThen({
    title: `Rotate the webhook URL for "${task.title}"?`,
    detail:
      "The current URL stops working at once. Update anything that calls it.",
    confirmLabel: "Rotate",
    tone: "alert",
    run: () => rotateWebhook(task.id),
    success: `New webhook URL for "${task.title}".`,
    failure: (err) => taskErrorMessage(err, "Couldn't rotate the webhook URL"),
  });
}
