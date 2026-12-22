import { expect, test } from "bun:test";
import { createComponent, renderToString } from "@solidjs/web";
import type { ChatMessage } from "../model";
import { MessageItem } from "./MessageItem";

const stopped = (
  role: ChatMessage["role"],
  blockedDetail: string,
): ChatMessage => ({
  id: "m-1",
  role,
  content: role === "user" ? "the question" : "",
  blocks: [],
  blocked: true,
  blockedDetail,
  createdAt: "2026-12-22T00:00:00Z",
});

const rendered = (message: ChatMessage): string =>
  renderToString(() =>
    createComponent(MessageItem, { message, onContinue: () => {} }),
  );

test.each(["user", "assistant", "subagent", "notice"] as const)(
  "the operator's stop shows once on a %s row, with Continue",
  (role) => {
    const html = rendered(stopped(role, "cancelled by the operator"));
    expect(html.split("Stopped by you")).toHaveLength(2);
    expect(html).toContain("Continue");
    expect(html).not.toContain("Stopped:");
  },
);

test("an answer a stopped regenerate gave back has a note and no Continue", () => {
  const html = rendered(
    stopped("assistant", "regenerate unanswered: cancelled by the operator"),
  );
  expect(html).toContain("Regenerate stopped by you");
  expect(html).not.toContain("Continue");
});

test("a failure keeps its warning and its reason", () => {
  const html = rendered(stopped("assistant", "no activity for 2 minutes"));
  expect(html).toContain("Stopped: no activity for 2 minutes");
  expect(html).toContain("Continue");
});
