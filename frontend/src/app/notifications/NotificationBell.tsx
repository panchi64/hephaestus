import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Icon,
  Popover,
  RAIL_ICON_BUTTON_CLASS,
  StatusCell,
  Tooltip,
} from "~/ui";
import { useNotifications } from "~/lib/stores/notifications";
import { NotificationPanel } from "./NotificationPanel";
import { useNotificationLock } from "./useNotificationLock";

/** The rail's bell with an unread badge, opening the notification panel: a cell of the
 *  footer strip, or a square of the collapsed rail. Read state and dedupe are
 *  backend-owned; this renders the store and keeps it on the Private area's lock. */
export function NotificationBell(props: {
  variant: "cell" | "square";
}): JSX.Element {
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
  const mark = (): JSX.Element => (
    <Show when={notifications.unreadCount > 0}>
      <span class="flex h-4 min-w-4 items-center justify-center bg-bright px-0.5 font-mono text-micro font-bold text-bg">
        {badge()}
      </span>
    </Show>
  );

  return (
    <Popover
      align="right"
      // Rows wrap rather than clip, so the panel is wide enough to keep them a few lines tall.
      panelClass="w-96 max-h-96 flex flex-col overflow-hidden"
      trigger={({ open, setOpen }) => (
        <Show
          when={props.variant === "cell"}
          fallback={
            <Tooltip label="Notifications" side="right" class="block">
              <button
                type="button"
                aria-label={label()}
                class={RAIL_ICON_BUTTON_CLASS}
                onClick={() => setOpen(!open())}
              >
                <Icon name="bell" size={16} />
                <span class="absolute top-0 right-0">{mark()}</span>
              </button>
            </Tooltip>
          }
        >
          <StatusCell
            aria-label={label()}
            active={open()}
            onClick={() => setOpen(!open())}
          >
            <Icon name="bell" size={16} />
            {mark()}
          </StatusCell>
        </Show>
      )}
      panel={({ close }) => <NotificationPanel close={close} />}
    />
  );
}
