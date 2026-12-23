import { afterAll, beforeAll, expect, spyOn, test } from "bun:test";
import { createRoot, createSignal, flush } from "solid-js";
import { api } from "~/lib/api";
import { agent } from "./__fixtures__/subagent";
import type { Subagent } from "./data";
import { createChatStream } from "./stream/chatStream";
import { resumeOnReturn } from "./stream/resumeOnReturn";
import { useSubagentTranscript, watchEndings } from "./subagentTranscript";

const real = { document: globalThis.document, window: globalThis.window };
const target = new EventTarget();

beforeAll(() => {
  Object.assign(globalThis, {
    document: Object.assign(new EventTarget(), { visibilityState: "visible" }),
    window: target,
  });
});

afterAll(() => {
  Object.assign(globalThis, real);
});

test("a message to an agent names no model, level or agent, so it keeps its own", async () => {
  // Refused, so nothing goes on to open a stream.
  const post = spyOn(api, "post").mockRejectedValue({ detail: "no" });
  const { stream, dispose } = createRoot((end) => ({
    stream: createChatStream(
      () => undefined,
      () => "c-a",
    ),
    dispose: end,
  }));
  flush();
  expect(await stream.send("Which file?", [])).toBe(false);
  const [path, body] = post.mock.calls[0] ?? [];
  expect(path).toBe("/chat");
  expect(body).toMatchObject({ prompt: "Which file?", conversation_id: "c-a" });
  const sent = JSON.parse(JSON.stringify(body)) as Record<string, unknown>;
  for (const own of [
    "endpoint_id",
    "model",
    "effort",
    "permission_level",
    "agent",
  ])
    expect(sent).not.toHaveProperty(own);
  post.mockRestore();
  dispose();
});

test("the caller hears of a message once it is accepted, not when it is sent", async () => {
  const get = spyOn(api, "get").mockResolvedValue({ items: [] });
  let accept: (created: unknown) => void = () => {};
  const post = spyOn(api, "post").mockReturnValue(
    new Promise((resolve) => {
      accept = resolve;
    }),
  );
  let heard = 0;
  const { stream, dispose } = createRoot((end) => ({
    stream: createChatStream(
      () => undefined,
      () => "c-a",
      { onSendAccepted: () => heard++ },
    ),
    dispose: end,
  }));
  flush();
  const sent = stream.send("Which file?", []);
  await Bun.sleep(0);
  expect(heard).toBe(0);
  accept({ conversation_id: "c-a", queued_message_id: "q1", run_id: null });
  expect(await sent).toBe(true);
  expect(heard).toBe(1);
  post.mockRestore();
  get.mockRestore();
  dispose();
});

test("a thread that could not be read is read again on request", async () => {
  let reads = 0;
  const get = spyOn(api, "get").mockImplementation((path: string) => {
    if (path === "/conversations/c-a") reads++;
    return Promise.reject(new Error("offline"));
  });
  const { transcript, dispose } = createRoot((end) => ({
    transcript: useSubagentTranscript(() =>
      agent("a", { conversationId: "c-a" }),
    ),
    dispose: end,
  }));
  flush();
  await Bun.sleep(5);
  expect(transcript.failed()).toBe(true);
  const before = reads;

  transcript.retry();
  flush();
  expect(transcript.failed()).toBe(false);
  expect(transcript.loading()).toBe(true);
  await Bun.sleep(5);
  expect(reads).toBe(before + 1);
  expect(transcript.failed()).toBe(true);
  get.mockRestore();
  dispose();
});

test("coming back online picks up the run in flight, and nothing after the view closes", () => {
  const attached: unknown[] = [];
  let runId: string | null = null;
  const dispose = createRoot((end) => {
    resumeOnReturn({
      activeRunId: () => runId,
      sending: () => true,
      messages: [],
      lastSeq: () => 7,
      reattachRun: async (...args) => void attached.push(args),
    });
    return end;
  });
  target.dispatchEvent(new Event("online"));
  expect(attached).toEqual([]);
  runId = "r1";
  target.dispatchEvent(new Event("online"));
  document.dispatchEvent(new Event("visibilitychange"));
  expect(attached).toEqual([
    ["r1", { fromSeq: 7 }],
    ["r1", { fromSeq: 7 }],
  ]);
  dispose();
  target.dispatchEvent(new Event("online"));
  expect(attached).toHaveLength(2);
});

test("an ending is caught up on once, however often the roster is read after it", () => {
  let reads = 0;
  const done = (at: string) => agent("a", { status: "done", endedAt: at });
  const [who, setWho] = createSignal<Subagent>(agent("a"));
  const dispose = createRoot((end) => {
    watchEndings(who, () => reads++);
    return end;
  });
  flush();
  for (const card of [done("t1"), done("t1"), done("t1")]) {
    setWho(card);
    flush();
  }
  expect(reads).toBe(1);

  setWho(agent("a"));
  flush();
  setWho(done("t2"));
  flush();
  expect(reads).toBe(2);
  dispose();
});
