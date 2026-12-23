import { expect, spyOn, test } from "bun:test";
import { createRoot } from "solid-js";
import { createComponent, renderToString } from "@solidjs/web";
import { api } from "~/lib/api";
import { agent } from "../__fixtures__/subagent";
import type { ChatMessage } from "../model";
import { createApprovalOps } from "../stream/approvals";
import type { SubagentTranscript } from "../subagentTranscript";
import { AgentAsk } from "./AgentAskDock";

const messages: ChatMessage[] = [
  {
    id: "a1",
    role: "assistant",
    content: "",
    runId: "child-run",
    streaming: true,
    createdAt: "",
    blocks: [
      {
        kind: "host_command",
        id: "h1",
        command: {
          toolCallId: "t1",
          name: "shell_run_on_host",
          command: "make deploy",
          phase: "pending",
        },
      },
    ],
  },
];

const ops = () =>
  createApprovalOps({
    messages,
    patchById: () => {},
    sending: () => true,
    activeRunId: () => "child-run",
    reconcileStaleDecision: async () => {},
  });

test("a sub-agent's command shows with its Approve, not as still being read", () => {
  const transcript = {
    failed: () => false,
    failure: () => undefined,
    stream: { ...ops(), messages },
  } as unknown as SubagentTranscript;
  const html = renderToString(() =>
    createComponent(AgentAsk, {
      agent: agent("a", { status: "blocked", waitingOn: "approval" }),
      transcript,
      onSettled: () => {},
    }),
  );
  expect(html).toContain("make deploy");
  expect(html).toContain("Approve &amp; run");
  expect(html).not.toContain("Reading what it is asking for");
});

test("approving it answers the sub-agent's own run", async () => {
  const post = spyOn(api, "post").mockResolvedValue({ granted: [] });
  const { resolve, dispose } = createRoot((end) => ({
    resolve: ops().resolveHostCommands,
    dispose: end,
  }));
  const decision = { tool_call_id: "t1", approved: true };
  await resolve("a1", [decision]);
  expect(post).toHaveBeenCalledWith("/runs/child-run/approve", {
    decisions: [decision],
    answers: [],
  });
  post.mockRestore();
  dispose();
});
