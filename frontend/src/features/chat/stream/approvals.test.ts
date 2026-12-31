import { describe, expect, spyOn, test } from "bun:test";
import { createRoot } from "solid-js";
import { api } from "~/lib/api";
import { toast } from "~/ui";
import type { AssistantBlock, ChatMessage } from "../model";
import { createApprovalOps } from "./approvals";

/**
 * Whether the room is waiting on the operator — read off the blocks rather than tracked
 * beside them, which is the point of the memo and the thing worth pinning.
 *
 * It drives the nav rail's warn tone and the favicon tint from any screen, so both
 * directions are load-bearing: missing a park leaves a run stalled with nothing on
 * screen saying so, and a flag that fails to clear leaves the whole shell claiming a
 * decision is owed forever. The subtle half is *which* turn it reads: a park is by
 * definition the live turn waiting, so a pending-looking block on an older turn — a
 * card left stale by a decision made in another tab — must not answer for it.
 */

function ask(over: Partial<ChatMessage> = {}, ...blocks: AssistantBlock[]) {
  return {
    id: "a1",
    role: "assistant",
    content: "",
    blocks,
    createdAt: "",
    ...over,
  } as ChatMessage;
}

const approval = (stale = false): AssistantBlock => ({
  kind: "approval",
  id: "ap1",
  approval: {
    toolCallId: "t1",
    name: "shell_run_command",
    args: {},
    summary: "Runs ls",
    stale,
  },
});

const host = (phase: "pending" | "running" | "stale"): AssistantBlock => ({
  kind: "host_command",
  id: "hc1",
  command: { toolCallId: "t2", name: "run_host_command", command: "ls", phase },
});

/** Answers the turn's park over a backend that `answers`, and what is left on the turn. */
async function settlePark(
  answers: (turn: ChatMessage) => object,
): Promise<{ accepted: boolean; left: string[] }> {
  const turn = ask({ streaming: true, runId: "run-1" }, approval());
  const answer = Promise.withResolvers<object>();
  const post = spyOn(api, "post").mockReturnValue(answer.promise);
  const { ops, dispose } = createRoot((end) => ({
    ops: createApprovalOps({
      messages: [turn],
      patchById: (_, patch) => patch(turn),
      sending: () => true,
      activeRunId: () => "run-1",
      reconcileStaleDecision: async () => {},
    }),
    dispose: end,
  }));
  const submitted = ops.resolvePark("a1", {
    decisions: [{ tool_call_id: "t1", approved: true }],
  });
  try {
    answer.resolve(answers(turn));
  } catch (err) {
    answer.reject(err);
  }
  const accepted = await submitted;
  post.mockRestore();
  dispose();
  return {
    accepted,
    left: (turn.blocks ?? []).flatMap((b) =>
      b.kind === "approval" ? [b.approval.toolCallId] : [],
    ),
  };
}

describe("submitting a park", () => {
  test("a call the run stopped on meanwhile stays", async () => {
    const next: AssistantBlock = {
      kind: "approval",
      id: "ap2",
      approval: { toolCallId: "t9", name: "x", args: {}, summary: "" },
    };
    expect(
      await settlePark((turn) => {
        turn.blocks?.push(next);
        return {};
      }),
    ).toEqual({ accepted: true, left: ["t9"] });
  });

  test("a second press while the first is on its way sends nothing more", async () => {
    const turn = ask({ streaming: true, runId: "run-1" }, approval());
    const answer = Promise.withResolvers<object>();
    const post = spyOn(api, "post").mockReturnValue(answer.promise);
    const { ops, dispose } = createRoot((end) => ({
      ops: createApprovalOps({
        messages: [turn],
        patchById: () => {},
        sending: () => true,
        activeRunId: () => "run-1",
        reconcileStaleDecision: async () => {},
      }),
      dispose: end,
    }));
    const press = () =>
      ops.resolvePark("a1", {
        decisions: [{ tool_call_id: "t1", approved: true }],
      });
    const presses = [press(), press()];
    answer.resolve({});
    expect(await Promise.all(presses)).toEqual([true, true]);
    expect(post).toHaveBeenCalledTimes(1);
    // Settled, so a later ask for the same call can be answered again.
    expect(await press()).toBe(true);
    expect(post).toHaveBeenCalledTimes(2);
    post.mockRestore();
    dispose();
  });

  test("one that never landed says so, so its note is kept", async () => {
    const error = spyOn(toast, "error").mockReturnValue(0);
    expect(
      await settlePark(() => {
        throw new Error("offline");
      }),
    ).toEqual({ accepted: false, left: ["t1"] });
    expect(error).toHaveBeenCalled();
    error.mockRestore();
  });
});

function waiting(messages: ChatMessage[], sending = true): boolean {
  return createRoot((dispose) => {
    const ops = createApprovalOps({
      messages,
      patchById: () => {},
      sending: () => sending,
      activeRunId: () => "run-1",
      reconcileStaleDecision: async () => {},
    });
    const answer = ops.awaitingKind() !== null;
    dispose();
    return answer;
  });
}

describe("a live turn parked on a decision", () => {
  test("an undecided approval card is a park", () => {
    expect(waiting([ask({ streaming: true }, approval())])).toBe(true);
  });

  test("so is a host command still asking", () => {
    expect(waiting([ask({ streaming: true }, host("pending"))])).toBe(true);
  });

  test("a detached turn still counts — the run may be parked server-side", () => {
    expect(waiting([ask({ detached: true }, approval())])).toBe(true);
  });
});

describe("what is not a park", () => {
  test("no run in flight, whatever the transcript still shows", () => {
    // The run ended: the cards are history, and the shell must stop flagging them.
    expect(waiting([ask({ streaming: true }, approval())], false)).toBe(false);
  });

  test("a card left stale by a decision made somewhere else", () => {
    expect(waiting([ask({ streaming: true }, approval(true))])).toBe(false);
  });

  test("a host command that is already running", () => {
    expect(waiting([ask({ streaming: true }, host("running"))])).toBe(false);
  });

  test("a pending block on an earlier turn, while the live one asks nothing", () => {
    expect(
      waiting([
        ask({ id: "a0" }, approval()),
        ask({ id: "a1", streaming: true }),
      ]),
    ).toBe(false);
  });

  test("a turn with no blocks at all", () => {
    expect(waiting([ask({ streaming: true })])).toBe(false);
  });
});
