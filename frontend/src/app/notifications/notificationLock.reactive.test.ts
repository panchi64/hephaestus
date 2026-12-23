import { afterAll, afterEach, beforeEach, expect, test } from "bun:test";
import { createRoot, flush } from "solid-js";
import { provideThreadNavigator } from "~/features/chat/threadNavigation";
import { applyStatus, pinRequest, settlePin } from "~/features/private/store";
import {
  clearRead,
  dismiss,
  markAllRead,
  startNotifications,
  stopNotifications,
  useNotifications,
} from "~/lib/stores/notifications";
import type { Notification } from "~/lib/stream/notificationEvents";
import { openWaitingPrivateThread } from "./openWaiting";
import { useNotificationLock } from "./useNotificationLock";

/* The real store, lock and PIN prompt over a fake backend. */

const real = {
  fetch: globalThis.fetch,
  document: globalThis.document,
  window: globalThis.window,
  localStorage: globalThis.localStorage,
};

const make = (
  id: string,
  minute: number,
  over: Partial<Notification> = {},
): Notification => ({
  id,
  kind: "run_completed",
  title: id,
  body: null,
  conversationId: `thread-${id}`,
  runId: null,
  createdAt: new Date(2026, 11, 22, 12, minute).toISOString(),
  readAt: null,
  resolvedAt: null,
  private: false,
  ...over,
});

const ordinary = make("ordinary", 1);
const ask = make("ask", 3, { kind: "approval_needed", private: true });
const done = make("done", 2, { private: true });
const waiting = make("private-waiting", 3, {
  kind: "private_waiting",
  title: "A private thread needs your attention",
  conversationId: null,
});

let open = true;
let reachable = true;
let asks: Notification[] = [ask];
let reads = 0;
/** Holds the answers to list reads until it resolves. */
let hold: Promise<void> | null = null;
let say: (event: Record<string, unknown>) => void = () => {};
let release: () => void = () => {};

const listed = (): Notification[] =>
  open
    ? [...asks, done, ordinary]
    : asks.length
      ? [waiting, ordinary]
      : [ordinary];

async function backend(url: string, init?: RequestInit): Promise<Response> {
  const path = new URL(url).pathname;
  if (path === "/notifications/stream")
    return new Response(
      new ReadableStream<Uint8Array>({
        start(controller) {
          say = (event) =>
            controller.enqueue(
              new TextEncoder().encode(`data: ${JSON.stringify(event)}\n\n`),
            );
        },
      }),
    );
  if (!reachable) throw new TypeError("offline");
  if (path === "/private/status")
    return Response.json({
      pin_set: true,
      unlocked: open,
      relock_at: null,
      relock_minutes: 15,
    });
  if (path === "/notifications") {
    reads++;
    const items = listed();
    if (hold) await hold;
    const unreadCount = items.filter((n) => !n.readAt).length;
    return Response.json({ items, unreadCount });
  }
  if (init?.method === "POST") return new Response(null, { status: 204 });
  return Response.json([]);
}

async function settle(): Promise<void> {
  for (let i = 0; i < 8; i++) {
    await new Promise((r) => setTimeout(r, 0));
    flush();
  }
}

function hear(unlocked: boolean): void {
  applyStatus({
    pin_set: true,
    unlocked,
    relock_at: null,
    relock_minutes: 15,
  });
  flush();
}

function setArea(unlocked: boolean): void {
  open = unlocked;
  hear(unlocked);
}

const shown = () => {
  const { items, unreadCount } = useNotifications();
  return { ids: items.map((n) => n.id), unread: unreadCount };
};

beforeEach(async () => {
  const target = { addEventListener() {}, removeEventListener() {} };
  Object.assign(globalThis, {
    fetch: (url: string, init?: RequestInit) => backend(String(url), init),
    document: { ...target, visibilityState: "visible" },
    window: { ...target, innerWidth: 1200, innerHeight: 800 },
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  });
  open = true;
  reachable = true;
  asks = [ask];
  hold = null;
  hear(true);
  release = createRoot((dispose) => {
    useNotificationLock();
    return dispose;
  });
  startNotifications();
  await settle();
  reads = 0;
});

afterEach(async () => {
  settlePin(false);
  stopNotifications();
  release();
  await settle();
});

afterAll(() => {
  Object.assign(globalThis, real);
});

test("a lock drops private rows at once, then reads the row that stands for them", async () => {
  expect(shown()).toEqual({ ids: ["ask", "done", "ordinary"], unread: 3 });
  setArea(false);
  expect(shown()).toEqual({ ids: ["ordinary"], unread: 1 });
  await settle();
  expect(shown()).toEqual({ ids: ["private-waiting", "ordinary"], unread: 2 });
});

test("a lock drops private rows with the backend unreachable", async () => {
  reachable = false;
  setArea(false);
  await settle();
  expect(shown()).toEqual({ ids: ["ordinary"], unread: 1 });
});

test("an unlock reads back what the stream withheld", async () => {
  setArea(false);
  await settle();
  setArea(true);
  await settle();
  expect(shown()).toEqual({ ids: ["ask", "done", "ordinary"], unread: 3 });
  expect(reads).toBe(2);
});

test("a list read before the lock does not bring private rows back after it", async () => {
  let answer = (): void => {};
  hold = new Promise((resolve) => (answer = resolve));
  setArea(false);
  open = true; // The re-read reaches a backend that has not locked yet.
  await settle();
  open = false;
  answer();
  await settle();
  expect(shown().ids).not.toContain("ask");
});

test("a private event that outruns the lock is not shown or counted", async () => {
  setArea(false);
  await settle();
  say({
    type: "notification.created",
    seq: 9,
    ts: "",
    notification: make("late", 5, { private: true }),
  });
  await settle();
  expect(shown()).toEqual({ ids: ["private-waiting", "ordinary"], unread: 2 });
});

test("a failed dismissal does not put a private row back after a lock", async () => {
  reachable = false;
  const failed = [dismiss(["ask"]), markAllRead()];
  setArea(false);
  await Promise.all(failed);
  flush();
  expect(shown()).toEqual({ ids: ["ordinary"], unread: 1 });
});

test("clearing read rows leaves the waiting row", async () => {
  setArea(false);
  await settle();
  await markAllRead();
  await clearRead();
  flush();
  expect(shown()).toEqual({ ids: ["private-waiting"], unread: 0 });
});

function watchOpened(): { opened: string[]; stop: () => void } {
  const opened: string[] = [];
  const stop = provideThreadNavigator({
    pathname: () => "/calendar",
    state: () => undefined,
    go: (path) => opened.push(path),
  });
  return { opened, stop };
}

test("the waiting row asks for the PIN, then opens the thread that waits", async () => {
  setArea(false);
  await settle();
  const { opened, stop } = watchOpened();
  const opening = openWaitingPrivateThread();
  await settle();
  expect(pinRequest()?.mode).toBe("unlock");
  expect(opened).toEqual([]);

  setArea(true);
  settlePin(true);
  await opening;
  await settle();
  stop();
  expect(opened).toEqual(["/chat/thread-ask"]);
});

test("a dismissed PIN prompt opens nothing and leaves the row unread", async () => {
  setArea(false);
  await settle();
  const { opened, stop } = watchOpened();
  const opening = openWaitingPrivateThread();
  await settle();
  settlePin(false);
  await opening;
  await settle();
  stop();
  expect(opened).toEqual([]);
  expect(shown().unread).toBe(2);
});
