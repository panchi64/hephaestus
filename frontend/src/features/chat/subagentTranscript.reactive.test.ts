import { expect, spyOn, test } from "bun:test";
import { createRoot, createSignal, flush } from "solid-js";
import { api } from "~/lib/api";
import { agent } from "./__fixtures__/subagent";
import type { Subagent } from "./data";
import { createChatStream } from "./stream/chatStream";
import { watchEndings } from "./subagentTranscript";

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
