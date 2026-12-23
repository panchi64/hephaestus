import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Icon, Popover, StatusCell, Text } from "~/ui";
import { useNotifications } from "~/lib/stores/notifications";
import { NotificationPanel } from "./NotificationPanel";
import { useNotificationLock } from "./useNotificationLock";

/** The station bar's bell with an unread badge, opening the notification panel. Read
 *  state and dedupe are backend-owned; this renders the store and keeps it on the Private
 *  area's lock. */
export function NotificationBell(): JSX.Element {
  const notifications = useNotifications();
  useNotificationLock();

  const badge = () => {
    const c = notifications.unreadCount;
    return c > 9 ? "9+" : String(c);
  };
  const label = () =>
    notifications.unreadCount > 0
      ? `Notifications, ${notifications.unreadCount} unread`
      : "Notifications";

  return (
    <Popover
      align="left"
      // Rows wrap rather than clip, so the panel is wide enough to keep them a few lines tall.
      panelClass="w-96 max-h-96 flex flex-col overflow-hidden"
      trigger={({ open, setOpen }) => (
        <StatusCell
          aria-label={label()}
          title="Notifications"
          active={open()}
          onClick={() => setOpen(!open())}
        >
          <Icon name="bell" size={16} />
          <Show when={notifications.unreadCount > 0}>
            <Text
              variant="micro"
              tone="inverse"
              class="flex h-4 min-w-4 items-center justify-center bg-bright px-0.5 font-bold"
            >
              {badge()}
            </Text>
          </Show>
        </StatusCell>
      )}
      panel={({ close }) => <NotificationPanel close={close} />}
    />
  );
}
