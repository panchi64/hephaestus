import { afterEach, beforeEach, expect, jest, test } from "bun:test";
import { createRoot, createSignal, flush } from "solid-js";
import {
  startNotifications,
  stopNotifications,
} from "~/lib/stores/notifications";
import { FakeDocument, stubGlobals } from "../../../../test/fakePage";
import { acceptStream, type FakeConnection } from "../../../../test/fakeStream";
import { watchLateRuns } from "../historyLoad";
import type { HistoryStatus } from "../historyStatus";
import { refreshSessions, useChatSessions } from "./sessions";
import { useSessionsFreshness } from "./sessionsFreshness";

/* The real list, notification feed and poll over a fake backend, page and clock. */

let page: FakeDocument;
let connections: FakeConnection[] = [];
let paths: string[] = [];
let listed: { id: string; activity?: string }[] = [];
/** Answers to list reads, held while a test wants one in flight. */
let held: (() => void)[] | undefined;
let restore: () => void;

const LIST = "/conversations";
const STREAM = "/notifications/stream";
const asked = (path: string): number => paths.filter((p) => p === path).length;
/** List reads since `mount`. */
const reads = (): number => asked(LIST);

async function backend(url: string, init: RequestInit): Promise<Response> {
  const path = new URL(url).pathname;
  paths.push(path);
  if (path === STREAM) return acceptStream(connections, init);
  if (path === "/notifications")
    return Response.json({ items: [], unreadCount: 0 });
  const body = Response.json(
    listed.map((t) => ({
      ...t,
      title: t.id,
      created_at: "2026-12-22T10:00:00Z",
      updated_at: "2026-12-22T10:00:00Z",
      message_count: 1,
    })),
  );
  if (held) await new Promise<void>((answer) => held!.push(answer));
  return body;
}

/** Lets everything already answered land; no timer runs. */
async function settle(): Promise<void> {
  for (let i = 0; i < 60; i++) {
    await Promise.resolve();
    flush();
  }
}

async function pass(ms: number): Promise<void> {
  jest.advanceTimersByTime(ms);
  await settle();
}

/** The backend says the list changed, as it also does first thing on every connection. */
async function change(version = 1): Promise<void> {
  connections.at(-1)!.say(`event: threads\ndata: {"version":${version}}\n\n`);
  await settle();
}

let dispose: (() => void) | undefined;
let setSignedIn: (on: boolean) => void;

/** Mounts the owner and the feed as the shell does, and lets the first reads land. */
async function mount(): Promise<void> {
  dispose = createRoot((end) => {
    const [signedIn, set] = createSignal(true);
    setSignedIn = set;
    useChatSessions();
    useSessionsFreshness(signedIn);
    return end;
  });
  startNotifications();
  await settle();
  await change();
  paths = [];
}

beforeEach(() => {
  jest.useFakeTimers();
  page = new FakeDocument();
  restore = stubGlobals({
    document: page,
    window: new EventTarget(),
    fetch: backend,
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
  });
  connections = [];
  held = undefined;
  listed = [{ id: "a" }];
});

afterEach(async () => {
  dispose?.();
  dispose = undefined;
  stopNotifications();
  await settle();
  jest.useRealTimers();
  restore();
});

test("a change re-reads the list once, whatever its version, over one connection", async () => {
  await mount();
  listed = [{ id: "b" }];
  await change(2);
  expect(reads()).toBe(1);
  expect(useChatSessions()()?.map((s) => s.id)).toEqual(["b"]);
  await change(1);
  expect(reads()).toBe(2);
  expect(connections).toHaveLength(1);
  expect(new Set(paths)).toEqual(new Set([LIST]));
});

test("a burst during a read lets it land and queues one more", async () => {
  await mount();
  held = [];
  listed = [{ id: "b" }];
  await change();
  listed = [{ id: "c" }];
  for (let i = 0; i < 3; i++) await change();
  expect(reads()).toBe(1);

  held.shift()!();
  await settle();
  expect(useChatSessions()()?.map((s) => s.id)).toEqual(["b"]);
  expect(reads()).toBe(2);

  held.shift()!();
  await settle();
  expect(useChatSessions()()?.map((s) => s.id)).toEqual(["c"]);
  expect(reads()).toBe(2);
});

test("an action's own refresh and three changes during it make two reads", async () => {
  await mount();
  held = [];
  refreshSessions();
  await settle();
  for (let i = 0; i < 3; i++) await change();
  expect(reads()).toBe(1);
  held.shift()!();
  await settle();
  expect(reads()).toBe(2);
  held.shift()!();
  await settle();
  expect(reads()).toBe(2);
});

test("an action's own refresh doesn't wait, and covers a queued one", async () => {
  await mount();
  held = [];
  await change();
  await change();
  refreshSessions();
  await settle();
  expect(reads()).toBe(2);
  for (const answer of held.splice(0)) answer();
  await settle();
  expect(reads()).toBe(2);
});

test("a reconnect re-reads the list once", async () => {
  await mount();
  connections[0]!.end();
  await settle();
  await pass(500);
  expect(connections).toHaveLength(2);
  expect(reads()).toBe(0);
  await change();
  expect(reads()).toBe(1);
});

test("a quiet minute costs one read, and no sooner", async () => {
  listed = [{ id: "a", activity: "running" }];
  await mount();
  await pass(20_000);
  expect(reads()).toBe(0);
  await pass(39_999);
  expect(reads()).toBe(0);
  await pass(1);
  expect(reads()).toBe(1);
});

test("a hidden tab reads nothing, and showing it reads once for all that changed", async () => {
  await mount();
  page.show("hidden");
  await settle();
  for (let i = 0; i < 3; i++) await change();
  expect(connections[0]!.open).toBe(true);
  await pass(20_000);
  expect(reads()).toBe(0);
  page.show("visible");
  await settle();
  expect(reads()).toBe(1);

  page.show("hidden");
  await settle();
  page.show("visible");
  await settle();
  expect(reads()).toBe(1);
});

test("the fallback poll stays off in a hidden tab", async () => {
  await mount();
  page.show("hidden");
  await settle();
  await pass(300_000);
  expect(reads()).toBe(0);
});

test("a tab shown while disconnected reads once, when the stream is back", async () => {
  await mount();
  page.show("hidden");
  await settle();
  await change();
  connections[0]!.end();
  await settle();
  page.show("visible");
  await settle();
  expect(connections).toHaveLength(2);
  await change();
  expect(reads()).toBe(1);
});

test("nothing is read once the owner is gone or signed out", async () => {
  await mount();
  setSignedIn(false);
  await settle();
  await change();
  await pass(120_000);
  expect(reads()).toBe(0);
  dispose!();
  connections.at(-1)!.say("event: threads\ndata: {}\n\n");
  await pass(120_000);
  expect(reads()).toBe(0);
});

test("a run listed while the open thread's history loads is asked about again", async () => {
  await mount();
  let reloads = 0;
  const [history, setHistory] = createSignal<HistoryStatus>("loading");
  const end = createRoot((done) => {
    watchLateRuns({
      currentId: () => "a",
      history,
      reloadHistory: () => reloads++,
      sending: () => false,
      activeRunId: () => null,
    });
    return done;
  });
  await settle();
  listed = [{ id: "a", activity: "running" }];
  await change();
  expect(reloads).toBe(0);
  setHistory("ready");
  await settle();
  expect(reads()).toBe(2);
  expect(reloads).toBe(1);
  await settle();
  expect(reads()).toBe(2);
  end();
});
