import { describe, expect, test } from "bun:test";
import { liveLine } from "./liveLine";
import type { AssistantBlock } from "./model";

const running = (id: string, name: string): AssistantBlock => ({
  kind: "tool",
  id: `tool-${id}`,
  tool: { id, name, args: "", status: "running" },
});
const ask = running("t1", "ask_user_question");
const question = (answered: boolean): AssistantBlock => ({
  kind: "question",
  id: "question-t1",
  question: {
    toolCallId: "t1",
    questions: [],
    answers: answered ? [{ question: "Which?", selections: ["A"] }] : undefined,
  },
});

describe("the live line", () => {
  test("an open question outranks the call that asked it, until it is answered", () => {
    expect(liveLine([ask, question(false)])).toEqual({
      words: "Waiting for your answer",
    });
    expect(liveLine([question(true)])).toEqual({
      words: "Working",
      work: "think",
    });
  });

  test("a parked approval is waited for too", () => {
    const approval: AssistantBlock = {
      kind: "approval",
      id: "approval-t2",
      approval: { toolCallId: "t2", name: "mail_send", args: {}, summary: "" },
    };
    expect(liveLine([approval])).toEqual({
      words: "Waiting for your approval",
    });
  });

  test("a request being sent again reads as retrying, not as writing", () => {
    const text: AssistantBlock = { kind: "text", id: "x", text: "So" };
    expect(liveLine([text], true)).toEqual({ words: "Retrying" });
    expect(liveLine([text])).toEqual({ words: "Writing", work: "write" });
  });

  test("a turn with nothing in it yet is thinking", () => {
    expect(liveLine([])).toEqual({ words: "Starting", work: "think" });
  });

  test("calls at once share a kind of work only if they agree", () => {
    const read = running("a", "files_read_file");
    expect(liveLine([read])).toEqual({ words: "Running Read", work: "read" });
    expect(liveLine([read, running("b", "web_fetch")])).toEqual({
      words: "Running 2 tools",
      work: "read",
    });
    expect(liveLine([read, running("b", "web_search")])).toEqual({
      words: "Running 2 tools",
      work: "run",
    });
  });
});
