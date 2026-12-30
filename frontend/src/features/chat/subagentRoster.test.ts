import { describe, expect, test } from "bun:test";
import type { TaskItem } from "~/lib/stream";
import { agent } from "./__fixtures__/subagent";
import { isLive } from "./data/subagents";
import {
  activityLabel,
  arrange,
  asksOperator,
  byLaunch,
  chatAsks,
  countLabel,
  fullness,
  gaugeTone,
  nowLine,
  rosterCounts,
  stateSpec,
  wasStopped,
} from "./subagentRoster";

describe("who a blocked sub-agent waits on", () => {
  const approval = agent("a", { status: "blocked", waitingOn: "approval" });
  const question = agent("q", { status: "blocked", waitingOn: "question" });
  const parent = agent("p", { status: "blocked", waitingOn: "parent" });

  test("only an approval or a question is the operator's", () => {
    expect([approval, question, parent].map(asksOperator)).toEqual([
      true,
      true,
      false,
    ]);
    // An older backend doesn't say, and then the operator is the one to look.
    expect(asksOperator(agent("old", { status: "blocked" }))).toBe(true);
  });

  test("each reads in its own words, naming the agent it waits for", () => {
    expect(stateSpec(approval).word).toBe("Needs your approval");
    expect(stateSpec(question).word).toBe("Has a question for you");
    expect(stateSpec(parent, "Talos").word).toBe("Waiting for Talos");
    expect(stateSpec(agent("r")).word).toBe("Running");
    expect(stateSpec(agent("d", { status: "done" })).word).toBe("Done");
  });
});

describe("the asks the chat draws", () => {
  const asking = (id: string, startedAt: string) =>
    agent(id, { status: "blocked", waitingOn: "approval", startedAt });

  test("the operator's only, longest running first", () => {
    const cards = [
      agent("working"),
      asking("late", "2026-10-16T11:00:00Z"),
      agent("held", { status: "blocked", waitingOn: "parent" }),
      asking("early", "2026-10-16T09:00:00Z"),
    ];
    expect(chatAsks(cards, null).map((s) => s.id)).toEqual(["early", "late"]);
  });

  test("not the one whose own view is on screen", () => {
    expect(chatAsks([asking("a", "t")], "a")).toEqual([]);
  });
});

describe("what a launch row says its agent is on", () => {
  const tasks: TaskItem[] = [
    { id: "1", content: "Read it", status: "completed" },
    { id: "2", content: "Trace it", status: "in_progress" },
  ];

  test("its running task, then its words, then its brief", () => {
    expect(nowLine(agent("a", { tasks, summary: "so far", task: "do" }))).toBe(
      "Trace it",
    );
    expect(nowLine(agent("a", { summary: "## So far", task: "do" }))).toBe(
      "So far",
    );
    expect(nowLine(agent("a", { task: "do" }))).toBe("do");
  });

  test("a finished one says what it handed back, a failed one why", () => {
    expect(
      nowLine(agent("a", { status: "done", tasks, summary: "Found 3" })),
    ).toBe("Found 3");
    expect(
      nowLine(agent("a", { status: "failed", summary: "half", error: "boom" })),
    ).toBe("boom");
    expect(
      nowLine(
        agent("a", {
          status: "failed",
          error: "status_code: 401, model_name: m, body: {'error': 'no'}",
        }),
      ),
    ).toBe("The endpoint refused your API key.");
  });
});

describe("the thread's status line", () => {
  const label = (...agents: Parameters<typeof rosterCounts>[0]) =>
    activityLabel(rosterCounts(agents));
  const asking = { status: "blocked", waitingOn: "approval" } as const;

  test("counts who is still at it, then who needs the operator", () => {
    expect(label(agent("a"))).toBe("1 sub-agent running");
    expect(
      label(
        agent("a"),
        agent("b", { status: "queued" }),
        agent("c", { status: "blocked", waitingOn: "parent" }),
        agent("d", asking),
      ),
    ).toBe("3 sub-agents running · 1 needs you");
    expect(label(agent("d", asking))).toBe("1 sub-agent needs you");
    expect(label(agent("d", asking), agent("e", asking))).toBe(
      "2 sub-agents need you",
    );
  });

  test("says nothing once they have all finished", () => {
    expect(label(agent("d", { status: "done" }))).toBe("");
  });
});

describe("arrange", () => {
  test("puts each child directly beneath its parent, one level down", () => {
    const placed = arrange([
      agent("a"),
      agent("b"),
      agent("a1", { parentConversationId: "c-a" }),
    ]);
    expect(placed.map((p) => [p.subagent.id, p.level])).toEqual([
      ["a", 0],
      ["a1", 1],
      ["b", 0],
    ]);
  });

  test("a card whose parent is not in the list is top level", () => {
    const placed = arrange([agent("x", { parentConversationId: "c-gone" })]);
    expect(placed).toEqual([{ subagent: placed[0]!.subagent, level: 0 }]);
  });

  test("deep nesting, siblings in list order, and an orphan in its own place", () => {
    const placed = arrange([
      agent("b"),
      agent("a-late", { parentConversationId: "c-a" }),
      agent("great", { parentConversationId: "c-grand" }),
      agent("a"),
      agent("orphan", { parentConversationId: "c-gone" }),
      agent("grand", { parentConversationId: "c-a-late" }),
      agent("a-early", { parentConversationId: "c-a" }),
    ]);
    expect(placed.map((p) => [p.subagent.id, p.level])).toEqual([
      ["b", 0],
      ["a", 0],
      ["a-late", 1],
      ["grand", 2],
      ["great", 3],
      ["a-early", 1],
      ["orphan", 0],
    ]);
  });

  test("a parent cycle still gives every card one row", () => {
    const placed = arrange([
      agent("p", { parentConversationId: "c-q" }),
      agent("q", { parentConversationId: "c-p" }),
    ]);
    expect(placed.map((p) => [p.subagent.id, p.level])).toEqual([
      ["p", 0],
      ["q", 1],
    ]);
  });
});

describe("byLaunch", () => {
  const order = (...agents: Parameters<typeof rosterCounts>[0]) =>
    agents.sort(byLaunch).map((s) => s.id);
  const first = { startedAt: "2026-10-16T09:00:00Z" };
  const second = { startedAt: "2026-10-16T10:00:00Z" };
  const third = { startedAt: "2026-10-16T11:00:00Z" };

  test("keeps launch order whatever state each one is in", () => {
    expect(
      order(
        agent("c", { ...third, status: "blocked" }),
        agent("b", { ...second, status: "queued" }),
        agent("a", { ...first, status: "running" }),
      ),
    ).toEqual(["a", "b", "c"]);
    expect(
      order(
        agent("c", { ...third, status: "running" }),
        agent("b", { ...second, status: "failed" }),
        agent("a", { ...first, status: "done" }),
      ),
    ).toEqual(["a", "b", "c"]);
  });

  test("two launched at the same instant keep one order between reads", () => {
    expect(order(agent("a"), agent("b"))).toEqual(["a", "b"]);
    expect(order(agent("b"), agent("a"))).toEqual(["a", "b"]);
  });
});

describe("fullness", () => {
  test("is null until something has measured it", () => {
    expect(fullness({ contextUsed: null, contextWindow: 1000 })).toBeNull();
    expect(fullness({ contextUsed: 10, contextWindow: 0 })).toBeNull();
  });

  test("rounds to a percentage and clamps at 100", () => {
    expect(fullness({ contextUsed: 0, contextWindow: 1000 })).toBe(0);
    expect(fullness({ contextUsed: 425, contextWindow: 1000 })).toBe(43);
    expect(fullness({ contextUsed: 2000, contextWindow: 1000 })).toBe(100);
  });
});

test("gaugeTone turns amber at 75 and red at 90", () => {
  expect(gaugeTone(74)).toBe("default");
  expect(gaugeTone(75)).toBe("warn");
  expect(gaugeTone(89)).toBe("warn");
  expect(gaugeTone(90)).toBe("alert");
});

describe("countLabel", () => {
  test("lists the non-zero states that need a look", () => {
    const counts = rosterCounts([
      agent("o", { status: "blocked", waitingOn: "approval" }),
      agent("w", { status: "blocked", waitingOn: "parent" }),
      agent("r1"),
      agent("r2"),
      agent("q1", { status: "queued" }),
      agent("q2", { status: "queued" }),
      agent("f", { status: "failed" }),
      agent("d", { status: "done" }),
    ]);
    expect(countLabel(counts)).toBe(
      "1 needs you · 1 waiting · 2 running · 2 queued · 1 failed",
    );
  });

  test("falls back to how they ended, and to nothing for no sub-agents", () => {
    expect(
      countLabel(
        rosterCounts([
          agent("d", { status: "done" }),
          agent("c", { status: "cancelled" }),
        ]),
      ),
    ).toBe("1 done · 1 stopped");
    expect(countLabel(rosterCounts([]))).toBe("");
  });
});

describe("a stopped sub-agent", () => {
  test("is one cut off by the operator or by a limit, not one that ended itself", () => {
    const were = (["cancelled", "stopped", "failed", "done"] as const).filter(
      (status) => wasStopped({ status }),
    );
    expect(were).toEqual(["cancelled", "stopped"]);
  });

  test("is finished, not waiting on the operator", () => {
    const stopped = agent("s", { status: "stopped" });
    expect(isLive(stopped)).toBe(false);
    expect(rosterCounts([stopped])).toEqual({
      asking: 0,
      waiting: 0,
      working: 0,
      queued: 0,
      failed: 0,
      stopped: 1,
      done: 0,
    });
  });
});
