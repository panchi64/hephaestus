import { createMemo, createSignal, For, onSettled, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { useNavigate } from "@solidjs/router";
import {
  Button,
  EmptyState,
  ErrorState,
  LoadingText,
  Tabs,
  Text,
  errorText,
  toast,
} from "~/ui";
import {
  canDismiss,
  isUnread,
  retryNotifications,
  useNotifications,
  type Refused,
} from "~/lib/stores/notifications";
import type { Notification } from "~/lib/stream/notificationEvents";
import { openThread } from "~/features/chat/data";
import { useSettingsRoute } from "../settings-dialog";
import { closeRailOverPage } from "../sidebar/railShape";
import { destinationOf } from "./destination";
import { groupByDay } from "./groupByDay";
import { NotificationRow } from "./NotificationRow";
import { openWaitingPrivateThread } from "./openWaiting";

type Tab = "unread" | "all";

/** Matches the rows' opacity transition, which reduced motion collapses to 0. */
const FADE_MS = 180;

/** Says that an action was refused; the store has already undone it. */
async function report(
  action: Promise<Refused | void>,
  what: string,
): Promise<void> {
  const refused = await action;
  if (refused) toast.error(`${what}: ${errorText(refused.error)}`);
}

export function NotificationPanel(props: { close: () => void }): JSX.Element {
  const notifications = useNotifications();
  const navigate = useNavigate();
  const settings = useSettingsRoute();
  const [tab, setTab] = createSignal<Tab>("unread");
  // Rows read since the panel opened stay on the Unread tab, so acting on one
  // doesn't move the list under the pointer.
  const [seen, setSeen] = createSignal<ReadonlySet<string>>(new Set());
  const [leaving, setLeaving] = createSignal(false);
  let fadeTimer: ReturnType<typeof setTimeout> | undefined;
  onSettled(() => () => clearTimeout(fadeTimer));

  const unreadRows = createMemo(() =>
    notifications.items.filter((n) => isUnread(n) || seen().has(n.id)),
  );
  const groups = createMemo(() => groupByDay(notifications.items, new Date()));
  const hasRead = () =>
    notifications.items.some((n) => n.readAt && canDismiss(n));
  const failure = createMemo(() => {
    const read = notifications.latestRead;
    return read.state === "failed" ? { hint: errorText(read.error) } : null;
  });
  const loading = () => notifications.latestRead.state === "loading";

  const remember = (ids: string[]) =>
    setSeen((prev) => new Set<string>([...prev, ...ids]));

  const markRead = (n: Notification) => {
    remember([n.id]);
    void report(notifications.markRead([n.id]), "Couldn't mark it as read");
  };

  const open = (n: Notification) => {
    props.close();
    closeRailOverPage();
    if (n.kind === "private_waiting") {
      // Left unread: opening a thread reads that thread's own notices.
      void openWaitingPrivateThread();
      return;
    }
    markRead(n);
    const to = destinationOf(n);
    if (to.at === "thread") openThread(to.id);
    else if (to.at === "settings") settings.show(to.section);
    else navigate(to.path);
  };

  const toggleRead = (n: Notification) => {
    if (n.readAt)
      void report(
        notifications.markUnread([n.id]),
        "Couldn't mark it as unread",
      );
    else markRead(n);
  };

  const markAllRead = () => {
    remember(unreadRows().map((n) => n.id));
    setLeaving(true);
    void report(notifications.markAllRead(), "Couldn't mark all as read");
    const reduced = window.matchMedia(
      "(prefers-reduced-motion: reduce)",
    ).matches;
    clearTimeout(fadeTimer);
    fadeTimer = setTimeout(
      () => {
        setSeen(new Set<string>());
        setLeaving(false);
      },
      reduced ? 0 : FADE_MS,
    );
  };

  const row = (n: Notification, fading: () => boolean) => (
    <NotificationRow
      notification={n}
      fading={fading()}
      onOpen={open}
      onToggleRead={toggleRead}
      onDismiss={(item) =>
        void report(
          notifications.dismiss([item.id]),
          "Couldn't dismiss the notification",
        )
      }
    />
  );

  /** What stands in for the rows: nothing under an error, and never "none" before the
   *  backend has answered. */
  const none = (icon: "check" | "bell", message: string): JSX.Element => (
    <Show when={!failure()}>
      <Show
        when={!loading()}
        fallback={
          <div class="px-4 py-8 text-center">
            <LoadingText label="Loading notifications" />
          </div>
        }
      >
        <EmptyState icon={icon} message={message} />
      </Show>
    </Show>
  );

  return (
    <div class="flex max-h-96 flex-col">
      <Tabs
        class="shrink-0 border-b border-line px-2 pt-1.5"
        items={[
          {
            value: "unread",
            label:
              notifications.unreadCount > 0
                ? `Unread (${notifications.unreadCount})`
                : "Unread",
          },
          { value: "all", label: "All" },
        ]}
        value={tab()}
        onChange={(v) => setTab(v === "all" ? "all" : "unread")}
        trailing={
          <>
            <Show when={tab() === "unread" && notifications.unreadCount > 0}>
              <Button variant="ghost" size="sm" onClick={markAllRead}>
                Mark all read
              </Button>
            </Show>
            <Show when={tab() === "all" && hasRead()}>
              <Button
                variant="ghost"
                size="sm"
                onClick={() =>
                  void report(
                    notifications.clearRead(),
                    "Couldn't clear the read notifications",
                  )
                }
              >
                Clear read
              </Button>
            </Show>
          </>
        }
      />
      <div class="min-h-0 flex-1 overflow-y-auto">
        <Show when={failure()}>
          {(why) => (
            <ErrorState
              message="Couldn't load notifications"
              hint={why().hint}
              onRetry={retryNotifications}
            />
          )}
        </Show>
        <Show
          when={tab() === "all"}
          fallback={
            <Show
              when={unreadRows().length > 0}
              fallback={none("check", "All caught up")}
            >
              <For each={unreadRows()}>{(n) => row(n, leaving)}</For>
            </Show>
          }
        >
          <Show
            when={notifications.items.length > 0}
            fallback={none("bell", "No notifications")}
          >
            <For each={groups()}>
              {(group) => (
                <section>
                  <Text variant="micro" tone="dim" class="block px-3 pb-1 pt-2">
                    {group.label}
                  </Text>
                  <For each={group.items}>{(n) => row(n, () => false)}</For>
                </section>
              )}
            </For>
          </Show>
        </Show>
        {/* The list continuing past the page held, which the badge may be counting. */}
        <Show when={notifications.hasOlder}>
          <div class="px-3 py-2">
            <Button
              variant="ghost"
              size="sm"
              class="w-full"
              disabled={notifications.loadingOlder}
              onClick={() =>
                void report(
                  notifications.loadOlder(),
                  "Couldn't load older notifications",
                )
              }
            >
              {notifications.loadingOlder ? "Loading…" : "Load older"}
            </Button>
          </div>
        </Show>
      </div>
    </div>
  );
}
