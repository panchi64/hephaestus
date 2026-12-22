import type { SectionId } from "~/app/settings-dialog/sections";
import type {
  Notification,
  NotificationKind,
} from "~/lib/stream/notificationEvents";
import type { PagePath } from "~/routes";

export type Destination =
  | { at: "thread"; id: string }
  | { at: "page"; path: PagePath }
  | { at: "settings"; section: SectionId };

const HEALTH: Destination = { at: "settings", section: "health" };
const ROUTINES: Destination = { at: "page", path: "/tasks" };

/** Where a notice with no thread of its own is about. */
const WITHOUT_THREAD: Record<NotificationKind, Destination> = {
  approval_needed: { at: "page", path: "/" },
  private_waiting: { at: "settings", section: "private-chats" },
  run_completed: { at: "page", path: "/" },
  run_failed: { at: "page", path: "/" },
  run_restore_failed: { at: "page", path: "/" },
  save_failed: HEALTH,
  vm_down: { at: "settings", section: "platform-vm" },
  reminder: ROUTINES,
  task_outcome: ROUTINES,
  system: HEALTH,
};

/** What opening a notification shows. Every one leads somewhere. */
export function destinationOf(
  n: Pick<Notification, "kind" | "conversationId">,
): Destination {
  return n.conversationId
    ? { at: "thread", id: n.conversationId }
    : WITHOUT_THREAD[n.kind];
}
