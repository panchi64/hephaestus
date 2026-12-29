import { afterEach, beforeEach, expect, jest, test } from "bun:test";
import { FakeDocument, stubGlobals } from "../../../test/fakePage";
import { acceptStream, type FakeConnection } from "../../../test/fakeStream";
import {
  FakeLocks,
  fakeChannels,
  type FakePort,
} from "../../../test/fakeWindows";
import { streamNotifications } from "./notificationStream";

let page: FakeDocument;
let connections: FakeConnection[];
let ports: FakePort[];
let locks: FakeLocks;
let refusal: number | undefined;
let windows: { close: () => void }[];
let restore: () => void;

beforeEach(() => {
  jest.useFakeTimers();
  page = new FakeDocument();
  connections = [];
  windows = [];
  refusal = undefined;
  locks = new FakeLocks();
  const channels = fakeChannels();
  ports = channels.ports;
  restore = stubGlobals({
    document: page,
    window: new EventTarget(),
    navigator: { locks },
    BroadcastChannel: channels.BroadcastChannel,
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    fetch: async (_url: string, init: RequestInit) =>
      refusal === undefined
        ? acceptStream(connections, init)
        : new Response(null, { status: refusal }),
  });
});

afterEach(async () => {
  for (const w of windows) w.close();
  await settle();
  jest.useRealTimers();
  restore();
});

async function settle(): Promise<void> {
  for (let i = 0; i < 60; i++) await Promise.resolve();
}

async function pass(ms: number): Promise<void> {
  for (let at = 0; at < ms; at += 500) {
    jest.advanceTimersByTime(500);
    await settle();
  }
}

async function openWindow() {
  const stop = new AbortController();
  const heard = {
    seqs: [] as number[],
    states: [] as string[],
    threads: 0,
    ended: false,
  };
  const close = (): void => stop.abort();
  windows.push({ close });
  void streamNotifications({
    signal: stop.signal,
    onEvent: (event) => heard.seqs.push(event.seq),
    onStateChange: (state) => heard.states.push(state),
    onThreadsChanged: () => heard.threads++,
  }).then(() => {
    heard.ended = true;
  });
  await settle();
  return { heard, close };
}

async function say(seq: number, on = connections.at(-1)!): Promise<void> {
  on.say(`id: ${seq}\ndata: {"seq":${seq}}\n\n`);
  await settle();
}
const live = (): number => connections.filter((c) => c.open).length;

/** Freezes the window holding the connection. The lock stays its own. */
function freeze(port: FakePort): void {
  port.frozen = true;
  locks.untold = [];
}

/** Wakes that window, which hears from the other windows before it hears of its lock. */
async function thaw(port: FakePort): Promise<void> {
  const lost = locks.untold ?? [];
  locks.untold = null;
  port.thaw();
  await settle();
  for (const tell of lost) tell();
}

test("several windows share one connection, and each hears everything", async () => {
  const first = await openWindow();
  const second = await openWindow();
  const third = await openWindow();
  await say(1);
  connections[0].say("event: threads\ndata: {}\n\n");
  await settle();
  expect(connections).toHaveLength(1);
  for (const { heard } of [first, second, third]) {
    expect(heard.seqs).toEqual([1]);
    expect(heard.states.at(-1)).toBe("open");
  }
  // A window that joins later is also told once that the list may have changed.
  expect([first, second].map((w) => w.heard.threads)).toEqual([1, 2]);
});

test("closing the window with the connection hands it on where it left off", async () => {
  const first = await openWindow();
  await say(7);
  const second = await openWindow();
  first.close();
  await settle();
  expect(live()).toBe(1);
  expect(connections).toHaveLength(2);
  expect(connections[1].lastEventId).toBe("7");
  await say(8);
  expect(second.heard.seqs).toEqual([8]);
  expect(first.heard.seqs).toEqual([7]);
});

test("pings from the leading window keep the others waiting", async () => {
  await openWindow();
  await openWindow();
  for (let i = 0; i < 10; i++) {
    connections[0].say(": ping\n\n");
    await pass(15_000);
  }
  expect(connections).toHaveLength(1);
});

test("a visible window takes over from a frozen one, a hidden one does not", async () => {
  await openWindow();
  await openWindow();
  freeze(ports[0]);
  page.show("hidden");
  for (let i = 0; i < 6; i++) {
    connections[0].say(": ping\n\n");
    await pass(15_000);
  }
  expect(connections).toHaveLength(1);
  page.show("visible");
  await pass(4_000);
  expect(connections).toHaveLength(2);
});

test("a leader that freezes unnoticed is replaced once it has been silent too long", async () => {
  await openWindow();
  await openWindow();
  await pass(5_000);
  freeze(ports[0]);
  for (let i = 0; i < 4; i++) {
    connections[0].say(": ping\n\n");
    await pass(15_000);
  }
  expect(connections).toHaveLength(2);
});

test("a window opened beside a frozen leader is live within seconds", async () => {
  await openWindow();
  freeze(ports[0]);
  const second = await openWindow();
  expect(second.heard.states).toEqual([]);
  await pass(3_000);
  expect(second.heard.states.at(-1)).toBe("open");
});

test("what a displaced leader says on waking changes nothing elsewhere", async () => {
  const first = await openWindow();
  await say(1);
  const second = await openWindow();
  freeze(ports[0]);
  page.show("visible");
  await pass(3_000);
  expect(connections).toHaveLength(2);
  await say(2, connections[1]);
  await say(3, connections[1]);

  // Its own connection had something left to read, and it reads that before anything else.
  await say(2, connections[0]);
  connections[0].end();
  await settle();
  await thaw(ports[0]);
  await settle();
  expect(second.heard.seqs).toEqual([2, 3]);
  expect(second.heard.states.at(-1)).toBe("open");
  expect(first.heard.seqs).toEqual([1, 2, 3]);
  expect(first.heard.states.at(-1)).toBe("open");

  await say(4, connections[1]);
  await pass(20_000);
  expect(live()).toBe(1);
  expect(first.heard.seqs.at(-1)).toBe(4);
  expect(second.heard.seqs.at(-1)).toBe(4);
});

test("a window that slept leaves a working leader its connection", async () => {
  await openWindow();
  const second = await openWindow();
  ports[1].frozen = true;
  await say(1);
  // Its timer fires once on waking, before anything it was sent is delivered.
  jest.setSystemTime(Date.now() + 600_000);
  jest.advanceTimersByTime(1_000);
  await settle();
  ports[1].thaw();
  await pass(5_000);
  expect(connections).toHaveLength(1);
  expect(second.heard.seqs).toEqual([1]);
});

test("a window that asks cuts the leader's backoff short", async () => {
  await openWindow();
  const second = await openWindow();
  refusal = 503;
  connections[0].end();
  await pass(20_000);
  expect(second.heard.states.at(-1)).toBe("reconnecting");
  refusal = undefined;
  // No time passes, and the page fires no event of its own.
  await openWindow();
  expect(connections).toHaveLength(2);
  expect(second.heard.states.at(-1)).toBe("open");
});

test("a rejected session ends the stream in every window", async () => {
  refusal = 401;
  const first = await openWindow();
  const second = await openWindow();
  expect(first.heard.ended).toBe(true);
  expect(second.heard.ended).toBe(true);
});

test("without usable Web Locks each window keeps its own connection", async () => {
  locks.refusal = new DOMException("storage is blocked", "SecurityError");
  await openWindow();
  const second = await openWindow();
  expect(live()).toBe(2);
  expect(second.heard.states.at(-1)).toBe("open");

  Object.defineProperty(globalThis, "navigator", {
    value: {},
    configurable: true,
    writable: true,
  });
  await openWindow();
  expect(live()).toBe(3);
});
