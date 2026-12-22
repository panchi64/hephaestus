import { afterEach, describe, expect, test } from "bun:test";
import { createRoot } from "solid-js";
import type { ChatMessage } from "../model";
import type { RestoreChoice } from "../rewindRestore";
import { createApprovalOps } from "./approvals";
import { createBranchingOps } from "./branching";

const realFetch = globalThis.fetch;
afterEach(() => {
  globalThis.fetch = realFetch;
});

/** Answers every POST with a 409 of `detail` once `before` has run, and every read with
 *  `body`. */
function backend(detail: string, body: unknown, before = () => {}): void {
  const respond = (init?: RequestInit): Response => {
    if (init?.method !== "POST") return new Response(JSON.stringify(body));
    before();
    return new Response(JSON.stringify({ detail }), { status: 409 });
  };
  globalThis.fetch = Object.assign(
    (_input: string | URL | Request, init?: RequestInit) =>
      Promise.resolve(respond(init)),
    { preconnect: realFetch.preconnect },
  );
}

const answer = (): ChatMessage => ({
  id: "a-1",
  role: "assistant",
  content: "",
  blocks: [],
  runId: "run-1",
  createdAt: "",
});

test("cancelling the second restore prompt frees the room", async () => {
  backend("a file changed since the rewind was previewed", {
    restore: [{ projectId: "p", path: "a.md" }],
    delete: [],
    conflicts: [],
    unrestorable: [],
    previewToken: "t",
  });
  const choices: RestoreChoice[] = ["restore", "cancel"];
  const sending: boolean[] = [];
  const ops = createBranchingOps({
    messages: [answer()],
    setMessages: () => {},
    setUsage: () => null,
    setSnapshots: () => [],
    conversationId: () => "c",
    holdThread: () => () => true,
    leftBehind: () => {},
    announceStart: () => () => {},
    sending: () => sending.at(-1) ?? false,
    setSending: (value) => sending.push(value),
    patchById: () => {},
    overrideSelection: () => null,
    driveRun: async () => {},
    reattachToLiveRun: async () => {},
    askRestore: async () => choices.shift() ?? "cancel",
  });

  await ops.regenerate("a-1");
  expect(choices).toEqual([]);
  expect(sending).toEqual([true, false]);
});

describe("a decision already made elsewhere", () => {
  async function decide(leaves: boolean): Promise<number> {
    const messages = [answer()];
    backend("already decided", {}, () => {
      if (leaves) messages.splice(0, 1, { ...answer(), id: "b-1" });
    });
    let reloads = 0;
    const { ops, dispose } = createRoot((end) => ({
      ops: createApprovalOps({
        messages,
        patchById: () => {},
        sending: () => true,
        activeRunId: () => "run-1",
        reconcileStaleDecision: async () => {
          reloads++;
        },
      }),
      dispose: end,
    }));
    await ops.resolveHostCommands("a-1", []);
    dispose();
    return reloads;
  }

  test("reloads its thread", async () => {
    expect(await decide(false)).toBe(1);
  });

  test("leaves a thread opened since alone", async () => {
    expect(await decide(true)).toBe(0);
  });
});
