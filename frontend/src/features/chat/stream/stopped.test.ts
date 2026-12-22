import { describe, expect, test } from "bun:test";
import { OPERATOR_STOP_DETAIL } from "../data/stopMarker";
import type { AssistantBlock, ChatMessage } from "../model";
import { markStopped } from "./stopped";

const user = (id: string): ChatMessage => ({
  id,
  role: "user",
  content: "go on",
  createdAt: "",
});
const answer = (id: string, blocks: AssistantBlock[]): ChatMessage => ({
  id,
  role: "assistant",
  content: "",
  blocks,
  runId: "run-1",
  createdAt: "",
});
const text = (body: string): AssistantBlock => ({
  kind: "text",
  id: "t",
  text: body,
});
const thinking: AssistantBlock = { kind: "thinking", id: "r", text: "hmm" };
const call = (status: "preparing" | "running"): AssistantBlock => ({
  kind: "tool",
  id: "c",
  tool: { id: "call-1", name: "web_search", args: "", status },
});

const marked = (messages: ChatMessage[]): string[] =>
  messages
    .filter((m) => m.blocked && m.blockedDetail === OPERATOR_STOP_DETAIL)
    .map((m) => m.id);

describe("markStopped marks the row the backend marks", () => {
  test.each([
    ["text", [thinking, text("half an ans")]],
    ["a call that was running", [call("running")]],
  ])("the answer, once it holds %s", (_name, blocks) => {
    const thread = [user("u"), answer("a", blocks)];
    markStopped(thread, "a");
    expect(marked(thread)).toEqual(["a"]);
  });

  test.each([
    ["nothing", []],
    ["reasoning alone", [thinking]],
    ["blank text", [text("\n")]],
    ["a call still being written", [call("preparing")]],
  ])("the prompt, when the answer holds %s", (_name, blocks) => {
    const thread = [user("u"), answer("a", blocks)];
    markStopped(thread, "a");
    expect(marked(thread)).toEqual(["u"]);
  });

  test.each(["subagent", "notice"] as const)(
    "the %s row that opened a turn with nothing written",
    (role) => {
      const thread = [user("u"), { ...user("r"), role }, answer("a", [])];
      markStopped(thread, "a");
      expect(marked(thread)).toEqual(["r"]);
    },
  );

  test("the first answer of a run a message split", () => {
    const thread = [
      user("u"),
      answer("a1", [text("first")]),
      user("u2"),
      answer("a2", [text("second")]),
    ];
    markStopped(thread, "a2");
    expect(marked(thread)).toEqual(["a1"]);
  });

  test("nothing, when the turn was already replaced", () => {
    const thread = [user("u"), answer("a", [text("x")])];
    markStopped(thread, "gone");
    expect(marked(thread)).toEqual([]);
  });
});

test("a call cut while it was being written leaves the screen", () => {
  const thread = [user("u"), answer("a", [text("half"), call("preparing")])];
  markStopped(thread, "a");
  expect(thread[1].blocks).toEqual([text("half")]);
});
