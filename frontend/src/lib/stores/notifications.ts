/**
 * Global notification store, separate from the per-run chat stream and alive for the
 * app's session.
 *
 * Read, emit and dedupe policy are the backend's. This store mirrors it — REST backfill
 * on (re)connect, live `notification.*` SSE events merged on top — and relays intent
 * (mark-read) back. A notification is read when the operator reads it: clicking a row,
 * MARK ALL READ, or opening the conversation it is about. Nothing here changes read state
 * on a timer.
 *
 * While the Private area is shut nothing about a private thread is held. The backend
 * leaves those out too, but what is held here can be older than the lock.
 *
 * `startNotifications()` once the session is authenticated, `stopNotifications()` on
 * logout/lock (`~/app/AppShell.tsx`). A module-level singleton: one operator, one feed.
 */
import { createSignal } from "solid-js";
import { api } from "~/lib/api";
import {
  reinsertRows,
  removeRows,
  restoreReadState,
  setReadState,
  upsertOrdered,
} from "./notificationList";
import {
  streamNotifications,
  type NotificationStreamState,
} from "~/lib/stream/notificationStream";
import type {
  Notification,
  NotificationsPage,
  NotificationStreamEvent,
} from "~/lib/stream/notificationEvents";

/** How many notifications to backfill on connect, and how many each LOAD OLDER
 *  adds. The panel pages further back through the endpoint's own `before`
 *  cursor — see `loadOlder`. */
const PAGE_SIZE = 50;

const [items, setItems] = createSignal<Notification[]>([]);
const [unreadCount, setUnreadCount] = createSignal(0);
// What `commit` last wrote. The signals answer reads with their committed value until the
// next flush, so every read-modify-write here starts from these instead: two events
// merged in one tick would otherwise both start from the same list and drop one.
let held: Notification[] = [];
let heldUnread = 0;
const [connectionState, setConnectionState] = createSignal<
  NotificationStreamState | "idle"
>("idle");
// Whether the backend has notifications older than the oldest one held. A full page
// means "probably more"; the first short page is the end of the history.
const [hasOlder, setHasOlder] = createSignal(false);
let moreOlder = false;
function commitOlder(more: boolean): void {
  moreOlder = more;
  setHasOlder(more);
}
const [loadingOlder, setLoadingOlder] = createSignal(false);

/** How the latest read of the newest page went. A failed one keeps what was held. */
export type NotificationsRead =
  | { state: "loading" }
  | { state: "ready" }
  | { state: "failed"; error: unknown };
const [latestRead, setLatestRead] = createSignal<NotificationsRead>({
  state: "loading",
});
let readFailed = false;
function commitRead(next: NotificationsRead): void {
  readFailed = next.state === "failed";
  setLatestRead(next);
}

// The newest notification the live stream created. Never set by a backfill, so a
// reconnect does not replay history as arrivals.
const [lastCreated, setLastCreated] = createSignal<Notification | null>(null);

let controller: AbortController | null = null;
let running = false;

// Backfill and stream connect concurrently, so stream events can land before the
// backfill's baseline `unreadCount`. They are buffered while a hydrate is in flight and
// replayed through the normal merge once it lands.
let hydrating = false;
let buffered: NotificationStreamEvent[] = [];

// Bumped on every backfill and on stop, so a read from a torn-down session, or from before
// the Private area's lock changed, never writes into newer state.
let generation = 0;
// Bumped whenever the list is replaced outright, which takes any optimistic change with it.
let replaced = 0;

// Whether the Private area is shut, once known.
let privateShut: boolean | undefined;

const mayHold = (n: Notification): boolean => !(privateShut && n.private);

/** Write the list and the badge in one synchronous frame, so they land as one change.
 *  Read-on-view reacts to the list by marking the open thread's rows read; run between
 *  two separate changes, its decrement would be overwritten and leave an unread count
 *  with no unread row. */
function commit(next: Notification[], count?: (c: number) => number): void {
  held = next;
  setItems(next);
  if (count) {
    heldUnread = count(heldUnread);
    setUnreadCount(heldUnread);
  }
}

/** Merge one notification by id, for `created` and `updated` alike. `unreadCount` moves
 *  only on a real read-state transition, so replaying an event can't double-count.
 *
 *  An `updated` for an id not held is an old notification the backfill's `unreadCount`
 *  already counted, so it is not counted again. One older than every row held is left for
 *  LOAD OLDER, which would otherwise page on from it and skip what lies between. */
function upsert(
  notification: Notification,
  kind: "created" | "updated" = "created",
): void {
  const { items: next, previous: was } = upsertOrdered(held, notification);
  const last = next[next.length - 1];
  if (!was && kind === "updated" && moreOlder && last === notification) return;
  const arrivedUnread = !was && kind === "created" && !notification.readAt;
  const becameUnread = was?.readAt && !notification.readAt;
  const becameRead = was && !was.readAt && notification.readAt;
  if (arrivedUnread || becameUnread) commit(next, (c) => c + 1);
  else if (becameRead) commit(next, (c) => Math.max(0, c - 1));
  else commit(next);
}

function applyDeleted(notification: Notification): void {
  const { items: next, removed } = removeRows(held, new Set([notification.id]));
  if (removed.length === 0) return;
  commit(next, removed[0].readAt ? undefined : (c) => Math.max(0, c - 1));
}

function applyStreamEvent(event: NotificationStreamEvent): void {
  if (event.type === "notification.deleted") {
    applyDeleted(event.notification);
    return;
  }
  if (!mayHold(event.notification)) return;
  const created = event.type === "notification.created";
  upsert(event.notification, created ? "created" : "updated");
  if (created) setLastCreated(event.notification);
}

function handleStreamEvent(event: NotificationStreamEvent): void {
  if (hydrating) {
    buffered.push(event);
    return;
  }
  applyStreamEvent(event);
}

/** Replace what is held with the backend's newest page. Every write re-checks `gen`, so a
 *  read that was superseded or torn down never touches live state. */
async function hydrate(signal: AbortSignal): Promise<void> {
  generation += 1;
  const gen = generation;
  hydrating = true;
  setLoadingOlder(false);
  try {
    const page = await api.get<NotificationsPage>(
      `/notifications?limit=${PAGE_SIZE}`,
      { signal },
    );
    if (gen !== generation) return; // superseded — a newer read owns the store now
    const shown = page.items.filter(mayHold);
    const left = page.items.filter((n) => !mayHold(n) && !n.readAt).length;
    replaced += 1;
    commit(shown, () => page.unreadCount - left);
    commitOlder(page.items.length === PAGE_SIZE);
    commitRead({ state: "ready" });
  } catch (error) {
    if (gen === generation) commitRead({ state: "failed", error });
  } finally {
    if (gen !== generation) return; // don't clobber a newer read's hydrating/buffered
    hydrating = false;
    const pending = buffered;
    buffered = [];
    for (const event of pending) applyStreamEvent(event);
  }
}

/** Start the live feed. Idempotent.
 *
 *  The caller decides whether the session is authenticated; holding no token is not the
 *  same fact, since a workspace with the auth gate off is unlocked without one. */
export function startNotifications(): void {
  if (running) return;
  running = true;
  const ac = new AbortController();
  controller = ac;
  setConnectionState("connecting");
  void streamNotifications({
    signal: ac.signal,
    onEvent: handleStreamEvent,
    onStateChange: (state) => {
      setConnectionState(state);
      // The stream replays only what it sent, never a page that failed to load.
      if (state === "open" && readFailed) retryNotifications();
    },
  });
  void hydrate(ac.signal);
}

/** Read the newest page again, after a read that failed. */
export function retryNotifications(): void {
  if (!controller) return;
  commitRead({ state: "loading" });
  void hydrate(controller.signal);
}

/** Follow the Private area's lock. Shutting drops what is held of private threads at once.
 *  Each change re-reads the list, since the stream replays nothing it withheld. */
export function setPrivateAreaOpen(open: boolean): void {
  const before = privateShut;
  privateShut = !open;
  if (before === privateShut) return;
  if (privateShut) {
    const { items: next, removed } = removeRows(held, (n) => n.private);
    const unread = removed.filter((n) => !n.readAt).length;
    if (removed.length > 0) commit(next, (c) => Math.max(0, c - unread));
    setLastCreated((n) => (n && !mayHold(n) ? null : n));
  }
  if (before !== undefined && controller) void hydrate(controller.signal);
}

const WAITING_PAGE_SIZE = 200;

/** The private thread that most recently began to wait on the operator, or null when none
 *  does. Only an open area answers. */
export async function findWaitingPrivateThread(): Promise<string | null> {
  let before = "";
  for (;;) {
    const { items: page } = await api.get<NotificationsPage>(
      `/notifications?limit=${WAITING_PAGE_SIZE}${before}`,
    );
    const waiting = page.find(
      (n) => n.private && n.kind === "approval_needed" && !n.resolvedAt,
    );
    if (waiting) return waiting.conversationId;
    if (page.length < WAITING_PAGE_SIZE) return null;
    before = `&before=${encodeURIComponent(page[page.length - 1].createdAt)}`;
  }
}

/** Tear down the live feed and clear all state, so logout/lock leaves nothing behind. */
export function stopNotifications(): void {
  running = false;
  generation += 1;
  controller?.abort();
  controller = null;
  hydrating = false;
  buffered = [];
  replaced += 1;
  commit([], () => 0);
  commitOlder(false);
  setLoadingOlder(false);
  setLastCreated(null);
  commitRead({ state: "loading" });
  setConnectionState("idle");
}

/** What an action resolves with when the backend refused it, once it has been undone. */
export interface Refused {
  error: unknown;
}

/** Page one more window of history in behind the oldest item held — the way to reach
 *  unread rows the badge counts but the first page doesn't hold. Dedupes by id, since a
 *  live `created` may have landed meanwhile.
 *
 *  `unreadCount` is not re-read from the page: it is the same global figure, and writing
 *  it back would clobber the optimistic decrement of a `markRead` in flight. */
export async function loadOlder(): Promise<Refused | void> {
  if (loadingOlder() || !hasOlder()) return;
  const oldest = held[held.length - 1];
  if (!oldest) return;
  const gen = generation;
  setLoadingOlder(true);
  try {
    const page = await api.get<NotificationsPage>(
      `/notifications?limit=${PAGE_SIZE}&before=${encodeURIComponent(oldest.createdAt)}`,
      { signal: controller?.signal },
    );
    if (gen !== generation) return; // superseded — a newer read owns the store now
    const ids = new Set(held.map((n) => n.id));
    commit([...held, ...page.items.filter((n) => !ids.has(n.id))]);
    commitOlder(page.items.length === PAGE_SIZE);
  } catch (error) {
    if (gen === generation) return { error };
  } finally {
    if (gen === generation) setLoadingOlder(false);
  }
}

/** Relay a change already shown, and undo it if that fails. An undo restores rows by id,
 *  never a snapshot of the list, so rows that landed meanwhile (a live `created`, a page
 *  LOAD OLDER fetched) survive it. Rows a lock has since dropped stay dropped, and
 *  uncounted. Once the list has been replaced there is nothing to undo, and it is read
 *  again, since that read may have crossed the failed request. */
async function relay(
  path: string,
  body: { ids: string[] } | undefined,
  undo: () => void,
): Promise<Refused | void> {
  const shownOn = replaced;
  try {
    await api.post(`/notifications/${path}`, body);
  } catch (error) {
    if (replaced === shownOn) undo();
    else if (controller) void hydrate(controller.signal);
    // Nobody is left to tell once the feed has stopped.
    if (running) return { error };
  }
}

/** Mark specific notifications read — optimistic, rolled back on failure. The backend's
 *  `notification.updated` echoes merge as no-ops. */
export async function markRead(ids: string[]): Promise<Refused | void> {
  if (ids.length === 0) return;
  // The rows this call actually flipped — its undo list, and its share of the badge.
  const { items: next, before: flipped } = setReadState(
    held,
    new Set(ids),
    new Date().toISOString(),
  );
  commit(next, (c) => Math.max(0, c - flipped.length));
  return relay("read", { ids }, () => {
    const back = flipped.filter(mayHold);
    commit(restoreReadState(held, back), (c) => c + back.length);
  });
}

/** Mark specific notifications unread — optimistic, rolled back on failure. */
export async function markUnread(ids: string[]): Promise<Refused | void> {
  if (ids.length === 0) return;
  const { items: next, before: flipped } = setReadState(
    held,
    new Set(ids),
    null,
  );
  commit(next, (c) => c + flipped.length);
  return relay("unread", { ids }, () => {
    const back = flipped.filter(mayHold);
    commit(restoreReadState(held, back), (c) => Math.max(0, c - back.length));
  });
}

/** Remove notifications — optimistic; the removed rows are put back on failure. */
export async function dismiss(ids: string[]): Promise<Refused | void> {
  if (ids.length === 0) return;
  const { items: next, removed } = removeRows(held, new Set(ids));
  const unreadRemoved = removed.filter((n) => !n.readAt).length;
  commit(next, (c) => Math.max(0, c - unreadRemoved));
  return relay("delete", { ids }, () => {
    const back = removed.filter(mayHold);
    const unreadBack = back.filter((n) => !n.readAt).length;
    commit(reinsertRows(held, back), (c) => c + unreadBack);
  });
}

/** Whether a row can be removed. The private-waiting row can't: it lasts as long as a
 *  thread behind it waits. */
export const canDismiss = (n: Notification): boolean =>
  n.kind !== "private_waiting";

/** Remove every read notification — optimistic; the removed rows are put back on failure. */
export async function clearRead(): Promise<Refused | void> {
  const { items: next, removed } = removeRows(
    held,
    (n) => Boolean(n.readAt) && canDismiss(n),
  );
  if (removed.length === 0) return;
  commit(next);
  return relay("clear_read", undefined, () => {
    commit(reinsertRows(held, removed.filter(mayHold)));
  });
}

/** Mark every one of the operator's unread notifications read.
 *
 *  It relays and zeroes unconditionally: the badge counts every notification the operator
 *  owns, including ones beyond the pages loaded here. A rollback restores the count that
 *  was on screen, and only the rows this call flipped. */
export async function markAllRead(): Promise<Refused | void> {
  const prevUnread = heldUnread;
  const { items: next, before: flipped } = setReadState(
    held,
    new Set(held.map((n) => n.id)),
    new Date().toISOString(),
  );
  commit(next, () => 0);
  return relay("read_all", undefined, () => {
    const back = flipped.filter(mayHold);
    commit(
      restoreReadState(held, back),
      () => prevUnread - (flipped.length - back.length),
    );
  });
}

/** Mark a conversation's unread notifications read, skipping `except`, and return the
 *  ids it marked. The read-on-view policy calls this from the chat screen and passes
 *  what it already marked, so a row the operator set back to unread stays unread. */
export function markConversationRead(
  conversationId: string,
  except: ReadonlySet<string> = new Set(),
): string[] {
  const ids = held
    .filter(
      (n) =>
        n.conversationId === conversationId && !n.readAt && !except.has(n.id),
    )
    .map((n) => n.id);
  void markRead(ids);
  return ids;
}

export function useNotifications() {
  return {
    /** Newest-first, unfiltered: exactly what the backend has handed over. */
    get items(): Notification[] {
      return items();
    },
    get unreadCount(): number {
      return unreadCount();
    },
    get connectionState(): NotificationStreamState | "idle" {
      return connectionState();
    },
    /** Whether there is history beyond what is held — the panel's LOAD OLDER. */
    get hasOlder(): boolean {
      return hasOlder();
    },
    get loadingOlder(): boolean {
      return loadingOlder();
    },
    get latestRead(): NotificationsRead {
      return latestRead();
    },
    get lastCreated(): Notification | null {
      return lastCreated();
    },
    loadOlder,
    markRead,
    markUnread,
    dismiss,
    clearRead,
    markAllRead,
    markConversationRead,
  };
}
