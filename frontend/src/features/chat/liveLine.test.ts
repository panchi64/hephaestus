import { describe, expect, test } from "bun:test";
import { liveLine } from "./liveLine";
import type { AssistantBlock } from "./model";

const ask: AssistantBlock = {
  kind: "tool",
  id: "tool-t1",
  tool: { id: "t1", name: "ask_user_question", args: "", status: "running" },
};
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
    expect(liveLine([ask, question(false)])).toBe("Waiting for your answer");
    expect(liveLine([question(true)])).toBe("Working");
  });

  test("a parked approval is waited for too", () => {
    const approval: AssistantBlock = {
      kind: "approval",
      id: "approval-t2",
      approval: { toolCallId: "t2", name: "mail_send", args: {}, summary: "" },
    };
    expect(liveLine([approval])).toBe("Waiting for your approval");
  });

  test("a request being sent again reads as retrying, not as writing", () => {
    const text: AssistantBlock = { kind: "text", id: "x", text: "So" };
    expect(liveLine([text], true)).toBe("Retrying");
    expect(liveLine([text])).toBe("Writing");
  });
});
