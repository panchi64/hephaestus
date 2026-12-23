import { afterEach, beforeEach, expect, jest, test } from "bun:test";
import { FakeDocument, stubGlobals } from "../../../test/fakePage";
import { acceptStream, type FakeConnection } from "../../../test/fakeStream";
import { streamLive, type LiveStreamState } from "./liveStream";
import { streamNotifications } from "./notificationStream";

let page: FakeDocument;
let connections: FakeConnection[];
let requests: number;
/** What each request is answered with instead of a stream. */
let refusal: number | undefined;
let stop: AbortController;
let restore: () => void;

beforeEach(() => {
  jest.useFakeTimers();
  page = new FakeDocument();
  connections = [];
  requests = 0;
  refusal = undefined;
  stop = new AbortController();
  restore = stubGlobals({
    document: page,
    window: new EventTarget(),
    localStorage: { getItem: () => null, setItem() {}, removeItem() {} },
    fetch: async (_url: string, init: RequestInit) => {
      requests++;
      return refusal === undefined
        ? acceptStream(connections, init)
        : new Response(null, { status: refusal });
    },
  });
});

afterEach(async () => {
  stop.abort();
  await settle();
  jest.useRealTimers();
  restore();
});

async function settle(): Promise<void> {
  for (let i = 0; i < 40; i++) await Promise.resolve();
}

async function pass(ms: number): Promise<void> {
  jest.advanceTimersByTime(ms);
  await settle();
}

const latest = (): FakeConnection => connections.at(-1)!;

/** Milliseconds until the next request, found by stepping the clock. */
async function untilNext(): Promise<number> {
  const before = requests;
  for (let waited = 0; waited <= 20_000; waited += 100) {
    if (requests > before) return waited;
    await pass(100);
  }
  throw new Error("no further request");
}

async function open(): Promise<{ frames: unknown[]; states: string[] }> {
  const frames: unknown[] = [];
  const states: LiveStreamState[] = [];
  void streamLive<unknown>({
    path: "/x",
    signal: stop.signal,
    onFrame: (frame) => frames.push(frame),
    onStateChange: (state) => states.push(state),
  });
  await settle();
  return { frames, states };
}

/** Closes the connection as soon as it has said something, and times the next one. */
async function closeAtOnce(): Promise<number> {
  latest().say("event: threads\ndata: {}\n\n");
  await settle();
  latest().end();
  await settle();
  return untilNext();
}

test("a server that closes every connection at once is asked ever less often", async () => {
  await open();
  const waits: number[] = [];
  for (let i = 0; i < 6; i++) waits.push(await closeAtOnce());
  expect(waits).toEqual([500, 1000, 2000, 4000, 8000, 10_000]);
});

test("a close after a healthy spell reconnects after the base delay, every time", async () => {
  await open();
  await closeAtOnce();
  await closeAtOnce();
  for (let restarts = 0; restarts < 3; restarts++) {
    await pass(5_000);
    latest().end();
    await settle();
    expect(await untilNext()).toBe(500);
  }
});

test("a refused connection backs off too", async () => {
  refusal = 503;
  await open();
  const waits: number[] = [];
  for (let i = 0; i < 3; i++) waits.push(await untilNext());
  expect(waits).toEqual([500, 1000, 2000]);
});

test("showing the page cuts a backoff short", async () => {
  await open();
  latest().end();
  await settle();
  page.show("visible");
  await settle();
  expect(connections).toHaveLength(2);
});

test("a silent connection is replaced, and pings keep one up", async () => {
  const { frames } = await open();
  await pass(20_000);
  latest().say(": ping\n\n");
  await settle();
  await pass(20_000);
  expect(connections).toHaveLength(1);
  await pass(10_000);
  expect(connections).toHaveLength(2);
  expect(frames).toEqual([]);
});

test("frames arrive whole, named or not, and the states follow the connection", async () => {
  const { frames, states } = await open();
  latest().say('event: threads\r\ndata: {"ver');
  await settle();
  expect(frames).toEqual([]);
  latest().say('sion":1}\r\n\r\ndata: 2\n\n');
  await settle();
  expect(frames).toEqual([
    { event: "threads", data: { version: 1 } },
    { event: undefined, data: 2 },
  ]);
  latest().end();
  await settle();
  await pass(500);
  expect(states[0]).toBe("connecting");
  expect(states.slice(1).filter((s, i) => s !== states[i])).toEqual([
    "open",
    "reconnecting",
    "open",
  ]);
});

for (const status of [401, 423])
  test(`a ${status} ends the stream for good`, async () => {
    await open();
    refusal = status;
    latest().end();
    await settle();
    await pass(500);
    expect(requests).toBe(2);
    await pass(60_000);
    expect(requests).toBe(2);
  });

test("an abort closes the connection and asks for no other", async () => {
  await open();
  stop.abort();
  await settle();
  expect(latest().open).toBe(false);
  await pass(60_000);
  expect(requests).toBe(1);
});

test("a `threads` frame leaves the notification resume point alone", async () => {
  const seqs: number[] = [];
  let changes = 0;
  void streamNotifications({
    signal: stop.signal,
    onEvent: (event) => seqs.push(event.seq),
    onThreadsChanged: () => changes++,
  });
  await settle();
  expect(latest().lastEventId).toBeNull();
  latest().say('event: threads\ndata: {"version":1798000894710}\n\n');
  latest().say('id: 7\ndata: {"seq":7}\n\n');
  latest().say('event: threads\ndata: {"version":1798000894711}\n\n');
  await settle();
  expect(seqs).toEqual([7]);
  expect(changes).toBe(2);
  latest().end();
  await settle();
  await pass(500);
  expect(latest().lastEventId).toBe("7");
});
