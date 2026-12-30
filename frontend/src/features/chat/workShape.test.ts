import { describe, expect, test } from "bun:test";
import {
  fitTicks,
  latestReason,
  latestStep,
  liveSteps,
  mergeTicks,
  workTicks,
  workTicksLabel,
} from "./workShape";
import { groupBlocks } from "./blocks";
import type { AssistantBlock, HostCommandPhase, ToolStatus } from "./model";

function tool(
  id: string,
  name: string,
  detail?: string,
  status: ToolStatus = "ok",
  narration?: string,
): AssistantBlock {
  return {
    kind: "tool",
    id,
    tool: { id, name, args: "", status, detail, narration },
  };
}

function narrated(id: string, narration: string, detail?: string) {
  return tool(id, "files_read_file", detail, "ok", narration);
}

function think(id: string): AssistantBlock {
  return { kind: "thinking", id, text: "considering" };
}

function host(
  id: string,
  phase: HostCommandPhase,
  command = "ls -la",
): AssistantBlock {
  return {
    kind: "host_command",
    id,
    command: {
      toolCallId: id,
      name: "shell_run_command",
      command,
      phase,
    },
  };
}

/** Through `groupBlocks`, the way the log builds the groups it hands over. */
function shape(blocks: AssistantBlock[]) {
  return { latest: latestStep(groupBlocks(blocks)) };
}

/** One stretch, as marks. */
const ticksOf = (blocks: AssistantBlock[], live = true) =>
  workTicks([groupBlocks(blocks)], { live });

function reason(blocks: AssistantBlock[]) {
  return latestReason(groupBlocks(blocks));
}

describe("latestStep reports the run's last step", () => {
  test("the latest call wins, not the first or the most frequent", () => {
    const s = shape([
      tool("a", "files_read_file", "src/a.ts"),
      tool("b", "files_read_file", "src/b.ts"),
      tool("c", "files_read_file", "src/c.ts"),
      tool("d", "web_search", "pydantic ai streaming"),
    ]);
    expect(s.latest).toEqual({
      icon: "search",
      label: "Web search",
      detail: "pydantic ai streaming",
    });
  });

  test("the step keeps the tool's own glyph and label, not its family's", () => {
    expect(shape([tool("a", "files_grep")]).latest).toMatchObject({
      icon: "search",
      label: "Search files",
    });
    expect(shape([tool("a", "files_read_file")]).latest).toMatchObject({
      icon: "file",
      label: "Read",
    });
  });

  test("a call with no salient argument still names its kind", () => {
    const s = shape([tool("a", "memory_recall")]);
    expect(s.latest?.label).toBe("Recall");
    expect(s.latest?.detail).toBeUndefined();
  });

  test("a step about a sub-agent says which, for the row to name it", () => {
    const merge: AssistantBlock = {
      kind: "tool",
      id: "a",
      tool: {
        id: "a",
        name: "agents_merge",
        args: "",
        status: "ok",
        detail: "fixer",
        agent: "fixer",
      },
    };
    expect(shape([merge]).latest?.agent).toBe("fixer");
  });

  test("an unregistered tool still gets a family glyph and a humanized label", () => {
    // `external_*` connector tools are discovered per operator and can never be
    // enumerated in the table, so the header must not depend on a table hit.
    expect(shape([tool("a", "external_linear_create_issue")]).latest).toEqual({
      icon: "plug",
      label: "Linear create issue",
      detail: undefined,
    });
  });

  test("reasoning is a step like any other when it is the last one", () => {
    const s = shape([tool("a", "web_search", "q"), think("b")]);
    expect(s.latest).toEqual({ icon: "cpu", label: "Reasoning" });
  });

  test("a command reads as its command line, under the tool that ran it", () => {
    expect(shape([host("a", "ok")]).latest).toEqual({
      icon: "terminal",
      label: "Shell",
      detail: "ls -la",
    });
  });

  test("a failure is marked on the step the run ended on, and nowhere else", () => {
    const failed = tool("a", "mail_send", "to Dana", "error");
    expect(shape([failed]).latest?.failed).toBe(true);
    expect(shape([host("a", "error")]).latest?.failed).toBe(true);
    expect(shape([failed, tool("b", "mail_send")]).latest?.failed).toBe(
      undefined,
    );
    expect(shape([failed, think("b")]).latest?.failed).toBe(undefined);
    expect(shape([host("a", "denied")]).latest?.failed).toBe(undefined);
  });

  test("a kind with no step of its own is scanned past, not led with", () => {
    // A View chip has no arm in `stepOf`, so the scan walks back past it.
    const s = shape([
      tool("a", "files_read_file", "agent.py"),
      { kind: "view_version", id: "v", snapshotId: "s1", title: "Chart" },
    ]);
    expect(s.latest).toEqual({
      icon: "file",
      label: "Read",
      detail: "agent.py",
    });
  });
});

describe("a fold made only of injected context still names itself", () => {
  test("the header says which block, and that it was put there", () => {
    // "injected" keeps the block from reading as work the model chose to do.
    const s = shape([
      {
        kind: "context",
        id: "c1",
        injection: {
          contributor: "skill_catalog",
          placement: "instructions",
          tokens: 900,
          text: "…",
          truncated: false,
        },
      },
    ]);
    expect(s.latest).toEqual({
      icon: "inject",
      label: "Skills",
      detail: "injected",
    });
  });
});

describe("the header's reason and the row beneath it", () => {
  test("it is the latest narration, and the step keeps its argument", () => {
    const blocks = [
      narrated("a", "Checking the old loop", "old.py"),
      narrated("b", "Finding where cancel is handled", "engine.py"),
    ];
    expect(reason(blocks)).toBe("Finding where cancel is handled");
    expect(shape(blocks).latest).toEqual({
      icon: "file",
      label: "Read",
      detail: "engine.py",
    });
  });

  test("a trailing step with no reason keeps the last stated one", () => {
    const blocks = [
      narrated("a", "Checking the old loop", "old.py"),
      think("b"),
    ];
    expect(reason(blocks)).toBe("Checking the old loop");
    expect(shape(blocks).latest?.label).toBe("Reasoning");
  });

  test("a host command's explanation is its reason", () => {
    const block = host("a", "ok");
    if (block.kind === "host_command")
      block.command.explanation = "Listing the tree";
    expect(reason([block])).toBe("Listing the tree");
  });

  test("a run nobody explained has no reason rather than a made-up one", () => {
    expect(reason([tool("a", "web_search", "q")])).toBeUndefined();
  });
});

describe("workTicks marks every step of a run", () => {
  const states = (blocks: AssistantBlock[]) =>
    ticksOf(blocks).map(({ state }) => state);

  test("a failure the run got past is hollow, and one it ended on is red", () => {
    const failed = tool("a", "mail_send", "to Dana", "error");
    const read = tool("b", "files_read_file", "a.ts");
    expect(states([read, failed])).toEqual(["done", "failed"]);
    expect(states([failed, read])).toEqual(["passed", "done"]);
    expect(states([host("a", "error"), think("b")])).toEqual([
      "passed",
      "done",
    ]);
  });

  test("context put there is no step, so the strip doesn't shrink when it goes", () => {
    const injected: AssistantBlock = {
      kind: "context",
      id: "c1",
      injection: {
        contributor: "skill_catalog",
        placement: "instructions",
        tokens: 900,
        text: "…",
        truncated: false,
      },
    };
    expect(states([injected, think("a")])).toEqual(["done"]);
  });

  test("the operator's own refusal is not a failure", () => {
    const refused = tool("a", "mail_send", "to Dana", "error");
    if (refused.kind === "tool") refused.tool.denied = true;
    expect(states([refused])).toEqual(["done"]);
    expect(states([host("a", "denied")])).toEqual(["done"]);
  });

  test("a call still going is live, and so is one waiting on the operator", () => {
    expect(
      states([
        tool("a", "web_search", "q", "running"),
        think("t"),
        host("b", "pending"),
      ]),
    ).toEqual(["live", "done", "live"]);
  });

  test("a call cut off with its turn is hollow, and is no failure", () => {
    const ticks = ticksOf(
      [think("t"), tool("a", "web_search", "q", "running")],
      false,
    );
    expect(ticks[1]).toEqual({
      state: "passed",
      label: "Web search · q · stopped",
    });
    expect(workTicksLabel(ticks)).toBe("2 steps");
  });

  test("commands decided together name the one that failed, red only if it was the last", () => {
    const batch = (...phases: [HostCommandPhase, HostCommandPhase]) =>
      ticksOf([host("a", phases[0], "npm test"), host("b", phases[1], "ls")]);
    expect(batch("error", "ok")).toEqual([
      { state: "passed", label: "Shell · npm test · failed", failed: true },
    ]);
    expect(batch("ok", "error")).toEqual([
      { state: "failed", label: "Shell · ls · failed", failed: true },
    ]);
    expect(batch("running", "ok")).toEqual([
      { state: "live", label: "Shell · npm test" },
    ]);
  });

  test("a mark names its step, and the strip says how many failed", () => {
    const ticks = ticksOf([
      tool("a", "files_read_file", "a.ts", "error"),
      think("b"),
      { kind: "view_version", id: "v", snapshotId: "s1", title: "Chart" },
    ]);
    expect(ticks.map(({ label }) => label)).toEqual([
      "Read · a.ts · failed",
      "Reasoning",
    ]);
    expect(workTicksLabel(ticks)).toBe("2 steps, 1 failed");
    expect(workTicksLabel(ticks.slice(1))).toBe("1 step");
  });

  test("a stretch is set apart from the one before it, and the first from nothing", () => {
    const ticks = workTicks(
      [groupBlocks([think("a"), think("b")]), groupBlocks([think("c")])],
      { live: false },
    );
    expect(ticks.map(({ gap }) => gap)).toEqual([undefined, undefined, true]);
  });

  test("reasoning still arriving is live, by the id the turn gives", () => {
    const groups = groupBlocks([tool("a", "web_search"), think("t")]);
    const progress = { live: true, thinkingId: "t" };
    expect(workTicks([groups], progress).map(({ state }) => state)).toEqual([
      "done",
      "live",
    ]);
    expect(liveSteps(groups, progress).map(({ id }) => id)).toEqual(["t"]);
    expect(liveSteps(groups, { ...progress, live: false })).toEqual([]);
  });
});

describe("marks joined to fit a height", () => {
  const many = (n: number, ...failed: number[]) =>
    ticksOf(
      Array.from({ length: n }, (_, i) =>
        tool(`${i}`, "web_search", "q", failed.includes(i) ? "error" : "ok"),
      ),
      false,
    );

  test("a joined mark says how many it stands for and keeps a failure", () => {
    const joined = mergeTicks(many(7, 2), 3);
    expect(joined.map(({ state, label }) => [state, label])).toEqual([
      ["passed", "3 steps, 1 failed"],
      ["done", "3 steps"],
      ["done", "Web search · q"],
    ]);
  });

  test("they are left alone while they fit, the spaces between stretches counted", () => {
    const ticks = workTicks(
      [groupBlocks([think("a"), think("b")]), groupBlocks([think("c")])],
      { live: false },
    );
    expect(fitTicks(ticks, 24)).toBe(ticks);
    // Three marks fit in 23px once the space between the stretches is given up.
    expect(fitTicks(ticks, 23).map(({ gap }) => gap)).toEqual([
      undefined,
      undefined,
      undefined,
    ]);
    expect(fitTicks(ticks, 12)).toHaveLength(2);
  });

  test("a turn of any length fits under a one-line answer", () => {
    for (const n of [5, 60, 400])
      expect(fitTicks(many(n), 24).length).toBeLessThanOrEqual(4);
  });
});
