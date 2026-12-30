import { afterEach, beforeEach, expect, jest, test } from "bun:test";
import { flush } from "solid-js";
import { fakeLocks, passTime, stubGlobals } from "../../../test/fakePage";
import { openStream } from "./openStream";
import { CROWDED_AT, crowded } from "./streamCount";

class FakeSocket {
  static all: FakeSocket[] = [];
  onopen: (() => void) | null = null;
  onmessage: ((event: { data: string | ArrayBuffer }) => void) | null = null;
  onclose: ((event: { wasClean: boolean }) => void) | null = null;
  sent: string[] = [];
  closed = false;
  readonly url: string;
  constructor(url: string) {
    this.url = url;
    FakeSocket.all.push(this);
  }
  send(text: string): void {
    this.sent.push(text);
  }
  close(): void {
    this.closed = true;
  }
  say(text: string): void {
    this.onmessage?.({ data: new TextEncoder().encode(text).buffer });
  }
}

/** Every window's held locks, as the browser keeps them. */
let held: { name: string }[];
let fetched: { url: string; headers: Headers }[];
let restore: () => void;

beforeEach(() => {
  FakeSocket.all = [];
  held = [];
  fetched = [];
  restore = stubGlobals({
    WebSocket: FakeSocket,
    localStorage: { getItem: () => "tok", setItem() {}, removeItem() {} },
    navigator: { locks: fakeLocks(held) },
    fetch: async (url: string, init: RequestInit) => {
      fetched.push({ url, headers: new Headers(init.headers) });
      return new Response("data: 1\n\n");
    },
  });
});

afterEach(() => restore());

const settle = async (): Promise<void> => {
  await Bun.sleep(1);
  flush();
};

async function opened(options = {}) {
  const answer = openStream("/runs/r1/events", options);
  const socket = FakeSocket.all.at(-1)!;
  socket.onopen?.();
  socket.onmessage?.({ data: '{"status":200}' });
  return { socket, res: await answer };
}

test("the stream is asked for in the first message, and its bytes come unchanged", async () => {
  const { socket, res } = await opened({ lastEventId: 7 });
  expect(socket.url).toBe("ws://127.0.0.1:8000/stream");
  expect(JSON.parse(socket.sent[0])).toEqual({
    path: "/runs/r1/events",
    token: "tok",
    last_event_id: 7,
  });
  socket.say("data: hé");
  socket.say("llo\n\n");
  socket.onclose?.({ wasClean: true });
  expect(await res.text()).toBe("data: héllo\n\n");
  expect(fetched).toHaveLength(0);
});

test("a refusal is a response with the backend's status and words", async () => {
  const answer = openStream("/runs/r1/events");
  const socket = FakeSocket.all[0];
  socket.onopen?.();
  socket.onmessage?.({
    data: '{"status":403,"body":"{\\"detail\\":\\"no\\"}"}',
  });
  const res = await answer;
  expect(res.status).toBe(403);
  expect(await res.json()).toEqual({ detail: "no" });
  expect(socket.closed).toBe(true);
});

test("a connection lost mid-stream is an error, not an end", async () => {
  const { socket, res } = await opened();
  socket.onclose?.({ wasClean: false });
  await expect(res.text()).rejects.toThrow("cut off");
});

test("an abort closes the socket, before the answer and after it", async () => {
  const early = new AbortController();
  const waiting = openStream("/x", { signal: early.signal });
  early.abort();
  await expect(waiting).rejects.toThrow("aborted");
  expect(FakeSocket.all[0].closed).toBe(true);

  const late = new AbortController();
  const { socket, res } = await opened({ signal: late.signal });
  late.abort();
  await expect(res.text()).rejects.toThrow("aborted");
  expect(socket.closed).toBe(true);
  await settle();
  expect(held).toHaveLength(0);
  expect(fetched).toHaveLength(0);
});

test("a reader that stops reading closes the socket", async () => {
  const { socket, res } = await opened();
  await res.body!.cancel();
  expect(socket.closed).toBe(true);
});

test("without WebSockets the stream comes over http", async () => {
  const answer = openStream("/runs/r1/events", { lastEventId: 7 });
  FakeSocket.all[0].onclose?.({ wasClean: false });
  const res = await answer;
  await settle();
  expect(held.map((lock) => lock.name)).toEqual(["heph.stream.http"]);
  expect(await res.text()).toBe("data: 1\n\n");
  const [{ url, headers }] = fetched;
  expect(url).toBe("http://127.0.0.1:8000/runs/r1/events");
  expect(headers.get("Authorization")).toBe("Bearer tok");
  expect(headers.get("Last-Event-ID")).toBe("7");
  await settle();
  expect(held).toHaveLength(0);
});

test("a socket that opens and is dropped before an answer falls back too", async () => {
  const answer = openStream("/x");
  FakeSocket.all[0].onopen?.();
  FakeSocket.all[0].onclose?.({ wasClean: false });
  expect(await (await answer).text()).toBe("data: 1\n\n");
  await settle();
  expect(held).toHaveLength(0);
});

test("a socket nothing answers is given up on, and skipped for a while", async () => {
  jest.useFakeTimers();
  // In the past, so the wait it leaves is over for every other test.
  jest.setSystemTime(new Date("2000-01-01"));
  try {
    const answer = openStream("/x");
    await passTime(4_999);
    expect(fetched).toHaveLength(0);
    await passTime(1);
    expect(await (await answer).text()).toBe("data: 1\n\n");
    expect(FakeSocket.all[0].closed).toBe(true);

    await (await openStream("/x")).text();
    expect(FakeSocket.all).toHaveLength(1);

    await passTime(60_000);
    await opened();
    expect(FakeSocket.all).toHaveLength(2);
    // An answered stream outlives the wait for one.
    await passTime(10_000);
    expect(FakeSocket.all[1].closed).toBe(false);
  } finally {
    jest.useRealTimers();
  }
});

test("the browser is crowded once every window's streams stay near the limit", async () => {
  jest.useFakeTimers();
  /** Other windows hold all but one of what is too many. */
  const others = (): void => {
    for (let i = held.length; i < CROWDED_AT.socket - 1; i++)
      held.push({ name: "heph.stream.socket" });
  };
  try {
    others();
    await opened();
    await passTime(1_000);
    held.splice(0, 100);
    await passTime(1_000);
    expect(crowded()).toBeNull();

    others();
    await opened();
    await passTime(1_000);
    expect(crowded()).toBeNull();
    await passTime(1_000);
    expect(crowded()).toBe("socket");

    // Other windows close, and this one opens nothing.
    held.splice(0, 100);
    await passTime(2_000);
    expect(crowded()).toBeNull();
  } finally {
    jest.useRealTimers();
  }
});
