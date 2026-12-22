/** Which views the side panel offers, which may open it by themselves, and which are
 *  waiting on the operator. */

import { describe, expect, test } from "bun:test";
import type { TaskItem } from "~/lib/stream/events";
import { agent } from "../__fixtures__/subagent";
import type { BranchState, ThreadChanges } from "../data";
import type { HostCommand, PlanDocument, PlanStatus } from "../model";
import { buildInventory } from "./sourceItems";
import {
  arrivalClaims,
  createSurfaceSources,
  type SurfaceDeps,
} from "./surfaceSources";
import { SURFACE_IDS } from "./surfaces";
import type { ViewItem } from "./viewItems";

const task: TaskItem = { id: "t", content: "read it", status: "pending" };

const planDoc = (status: PlanStatus, revision = 1): PlanDocument => ({
  title: "Rewrite the parser",
  body: "## Why\nIt is slow.",
  steps: ["read it", "change it"],
  status,
  revision,
});

const command = (phase: HostCommand["phase"]): HostCommand => ({
  toolCallId: `c-${phase}`,
  name: "shell_run_command",
  command: "bun run test",
  phase,
});

const viewItem = { key: "k", label: "V1", isLatest: true } as ViewItem;
const branch = { branch: "x" } as BranchState;

const sources = (over: Partial<SurfaceDeps> = {}) =>
  createSurfaceSources({
    viewItems: () => [],
    tasks: () => [],
    plan: () => null,
    branch: () => null,
    changes: () => null,
    subagents: () => [],
    commands: () => [],
    sources: () => buildInventory([]),
    browser: () => false,
    browserStarted: () => false,
    ...over,
  });

const offered = (over: Partial<SurfaceDeps> = {}) => {
  const all = sources(over);
  return SURFACE_IDS.filter((id) => all[id].available());
};

describe("availability", () => {
  test("a fresh thread offers nothing", () => {
    expect(offered()).toEqual([]);
  });

  test("each view waits on its own content", () => {
    const changed: ThreadChanges = {
      worktree: false,
      projects: [
        { projectId: "p", name: "api", homePath: "~/projects/api", files: [] },
      ],
    };
    expect(offered({ tasks: () => [task] })).toEqual(["tasks"]);
    expect(offered({ commands: () => [command("ok")] })).toEqual(["commands"]);
    expect(offered({ changes: () => changed })).toEqual(["diff"]);
    expect(offered({ viewItems: () => [viewItem] })).toEqual(["view"]);
    expect(offered({ browser: () => true })).toEqual(["browser"]);
    expect(offered({ subagents: () => [agent("a")] })).toEqual(["agents"]);
  });

  test("a worktree is what makes files browsable, with or without a version", () => {
    expect(offered({ branch: () => branch })).toEqual(["diff", "files"]);
  });

  test("a sub-agent's task list counts as the thread's", () => {
    const delegated = agent("a", { tasks: [task] });
    expect(offered({ subagents: () => [delegated] })).toEqual([
      "tasks",
      "agents",
    ]);
  });

  test("a plan stays offered once it has been answered", () => {
    expect(offered({ plan: () => planDoc("approved") })).toEqual(["plan"]);
  });
});

describe("opening the panel by itself", () => {
  test("a plan does while it waits on an answer, and not after", () => {
    expect(sources({ plan: () => planDoc("pending") }).plan.opensItself()).toBe(
      true,
    );
    for (const status of ["approved", "denied", "revising"] as PlanStatus[])
      expect(sources({ plan: () => planDoc(status) }).plan.opensItself()).toBe(
        false,
      );
  });

  test("a plan resubmitted after feedback is a new arrival; a re-render is not", () => {
    const key = (revision: number) =>
      sources({ plan: () => planDoc("pending", revision) }).plan.claimKey();
    expect(key(1)).not.toBe(key(2));
    expect(key(2)).toBe(key(2));
  });

  test("a browser does only for an opening the stream reported", () => {
    const found = sources({ browser: () => true });
    const started = sources({
      browser: () => true,
      browserStarted: () => true,
    });
    expect(found.browser.opensItself()).toBe(false);
    expect(started.browser.opensItself()).toBe(true);
  });

  test("work in progress never does, a failed command included", () => {
    const busy = sources({
      tasks: () => [task],
      subagents: () => [agent("a", { status: "blocked" })],
      commands: () => [command("error")],
      branch: () => branch,
    });
    expect(arrivalClaims(busy, () => true)).toEqual([]);
  });

  test("when two arrive together, the one waiting on an answer comes first", () => {
    const both = sources({
      plan: () => planDoc("pending"),
      viewItems: () => [viewItem],
    });
    expect(arrivalClaims(both, () => true)).toEqual(["plan", "view"]);
    // A spent claim is skipped.
    expect(arrivalClaims(both, (key) => !key.startsWith("plan:"))).toEqual([
      "view",
    ]);
  });
});

describe("needing the operator", () => {
  test("agents do for an approval or a question, not for their parent's answer", () => {
    const needs = (waitingOn: "approval" | "question" | "parent") =>
      sources({
        subagents: () => [agent("a", { status: "blocked", waitingOn })],
      }).agents.needsOperator();
    expect(needs("approval")).toBe(true);
    expect(needs("question")).toBe(true);
    expect(needs("parent")).toBe(false);
  });

  test("a plan does while it is pending", () => {
    expect(
      sources({ plan: () => planDoc("pending") }).plan.needsOperator(),
    ).toBe(true);
    expect(
      sources({ plan: () => planDoc("approved") }).plan.needsOperator(),
    ).toBe(false);
  });
});
