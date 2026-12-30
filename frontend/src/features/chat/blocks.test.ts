import { describe, expect, test } from "bun:test";
import {
  launchCount,
  liveToolGroupIds,
  groupBlocks,
  isWorkingMessage,
  opensOntoSomething,
  runningTools,
  splitTurn,
} from "./blocks";
import type {
  AssistantBlock,
  HostCommandPhase,
  ToolImage,
  ToolStatus,
} from "./model";

/** A tool block, named so an assertion can point at it by name. */
function tool(
  id: string,
  name = "web_search",
  status: ToolStatus = "ok",
): AssistantBlock {
  return { kind: "tool", id, tool: { id, name, args: "", status } };
}

/** A settled tool call that came back with a screenshot — or, given an empty list, one
 *  that reported no pictures at all. */
function shot(
  id: string,
  images: ToolImage[] = [{ mediaType: "image/png", data: "QUJD" }],
): AssistantBlock {
  return {
    kind: "tool",
    id,
    tool: { id, name: "browse_screenshot", args: "", status: "ok", images },
  };
}

function text(id: string, body = "done"): AssistantBlock {
  return { kind: "text", id, text: body };
}

/** The bare newline a model emits between two batches of tool calls. */
function blank(id: string, body = "\n\n"): AssistantBlock {
  return text(id, body);
}

function think(id: string): AssistantBlock {
  return { kind: "thinking", id, text: "considering" };
}

/** The chip that points at a captured version. */
function chip(id: string): AssistantBlock {
  return { kind: "view_version", id, snapshotId: `s-${id}`, title: "v1" };
}

function host(id: string, phase: HostCommandPhase): AssistantBlock {
  return {
    kind: "host_command",
    id,
    command: {
      toolCallId: id,
      name: "shell_run_on_host",
      command: "ls",
      phase,
    },
  };
}

/** A call that failed through the platform's own fault. */
function broken(id: string): AssistantBlock {
  return {
    kind: "tool",
    id,
    tool: {
      id,
      name: "files_read_file",
      args: "",
      status: "error",
      platform: true,
    },
  };
}

function launch(id: string, agent?: string): AssistantBlock {
  return {
    kind: "tool",
    id,
    tool: { id, name: "agents_spawn", args: "", status: "ok", agent },
  };
}

/** One block the chassis put in front of the model. */
function injected(id: string): AssistantBlock {
  return {
    kind: "context",
    id,
    injection: {
      contributor: "repo",
      placement: "instructions",
      tokens: 120,
      text: "…",
      truncated: false,
    },
  };
}

const LONG = "A finding that takes a while to say. ".repeat(10);

const split = (blocks: AssistantBlock[], streaming = false) =>
  splitTurn(groupBlocks(blocks), { streaming });
/** What the chat draws, by id. */
const chat = (blocks: AssistantBlock[], streaming = false): string[] =>
  split(blocks, streaming).main.map(({ id }) => id);
/** What the log holds: a remark by its id, a stretch as the ids of its steps. */
const trail = (
  blocks: AssistantBlock[],
  streaming = false,
): (string | string[])[] =>
  split(blocks, streaming).trail.map((entry) =>
    entry.kind === "note" ? entry.id : entry.groups.map(({ id }) => id),
  );

describe("which passages leave the chat", () => {
  test("a remark goes to the log, between the steps it was made between", () => {
    const blocks = [
      text("r"),
      tool("a"),
      text("s"),
      tool("b"),
      text("t", LONG),
    ];
    expect(chat(blocks)).toEqual(["t"]);
    expect(trail(blocks)).toEqual(["r", ["a"], "s", ["b"]]);
  });

  test("a finished turn that ends on a remark keeps the message before it, dimmed", () => {
    const blocks = [text("r"), tool("a"), text("s"), tool("b"), text("t")];
    expect(chat(blocks)).toEqual(["s", "t"]);
    expect(split(blocks).dimId).toBe("s");
    expect(trail(blocks)).toEqual(["r", ["a"], ["b"]]);
    // While it runs, the message may still grow into the answer.
    expect(chat(blocks, true)).toEqual(["t"]);
  });

  test("the latest one stays until a newer message has words in it", () => {
    expect(chat([text("r"), tool("a")], true)).toEqual(["r"]);
    expect(chat([text("r"), tool("a"), blank("t", "")], true)).toEqual([
      "r",
      "t",
    ]);
    expect(chat([text("r"), tool("a"), text("t", "S")], true)).toEqual(["t"]);
  });

  test("it is dimmed only while the turn works on after it", () => {
    expect(split([text("r")], true).dimId).toBeNull();
    expect(split([text("r"), tool("a")], true).dimId).toBe("r");
    expect(split([text("r"), tool("a"), text("t")], true).dimId).toBeNull();
  });

  test("a turn that stopped on a step keeps the last thing it said, bright", () => {
    const stopped = [text("r"), tool("a"), text("s", LONG), tool("b")];
    expect(chat(stopped)).toEqual(["s"]);
    expect(split(stopped).dimId).toBeNull();
  });

  test("an answer followed by one more call stays", () => {
    expect(chat([text("answer", LONG), tool("a"), text("t")])).toEqual([
      "answer",
      "t",
    ]);
  });

  test("a short answer stays when only bookkeeping comes before the next message", () => {
    const saved = [text("answer"), think("h"), tool("m", "memory_remember")];
    const end = text("t", LONG);
    expect(chat([...saved, end])).toEqual(["answer", "t"]);
    expect(chat([...saved, tool("a"), end])).toEqual(["t"]);
    // Work after the next message doesn't take it away again.
    expect(chat([...saved, text("s"), tool("a"), end])).toEqual([
      "answer",
      "t",
    ]);
  });

  test("a passage with no work after it is part of the answer", () => {
    expect(chat([tool("a"), text("s"), chip("v"), text("t")])).toEqual([
      "s",
      "v",
      "t",
    ]);
  });
});

test.each([
  ["Checking that next.", true],
  ["Found it: retries are set in `config`, not code.\nTesting now.", true],
  [LONG, false],
  ["First point.\n\nSecond point.", false],
  ["Here is why:\n- one\n- two", false],
  ["1. one\n2. two", false],
  ["## Result", false],
  ["```ts\nrun()\n```", false],
  ["| a | b |\n|---|---|", false],
  ["-5 degrees, so the pipe froze.", true],
])("isWorkingMessage(%j) is %p", (said, remark) => {
  expect(isWorkingMessage(said)).toBe(remark);
});

describe("what stays in the chat as well as counting as a step", () => {
  test("a settled turn's platform failure, and no ordinary one", () => {
    const blocks = [
      tool("a"),
      broken("b"),
      tool("c", "files_read_file", "error"),
      text("t"),
    ];
    expect(chat(blocks)).toEqual(["b", "t"]);
    expect(trail(blocks)).toEqual([["a", "b", "c"]]);
  });

  test("a picture, but not an empty list of them", () => {
    expect(chat([tool("a"), shot("b"), tool("c")])).toEqual(["b"]);
    expect(chat([tool("a"), shot("b", []), tool("c")])).toEqual([]);
  });

  test("a host command until it is decided and done", () => {
    expect(chat([host("a", "pending")])).toEqual(["a"]);
    expect(chat([host("a", "running")])).toEqual(["a"]);
    for (const phase of ["ok", "error", "denied"] as const)
      expect(chat([host("a", phase)])).toEqual([]);
  });

  test("a launch, since its row follows the agent, unless it was refused", () => {
    expect(chat([launch("a", "finder"), launch("refused")])).toEqual(["a"]);
  });

  test("the log doesn't draw them a second time", () => {
    const [stretch] = split([tool("a"), broken("b"), tool("c")]).trail;
    expect(stretch.kind === "steps" && stretch.rows.map((g) => g.id)).toEqual([
      "a",
      "c",
    ]);
  });

  test("a log with nothing else in it has nothing to open", () => {
    const opens = (blocks: AssistantBlock[]) =>
      opensOntoSomething(split(blocks).trail);
    expect(opens([shot("a"), text("t")])).toBe(false);
    expect(opens([shot("a"), tool("b"), text("t")])).toBe(true);
    expect(opens([text("r"), shot("a"), text("t", LONG)])).toBe(true);
  });

  test("a running call is the log's alone", () => {
    const blocks = [tool("a", "web_search", "running"), tool("b")];
    expect(chat(blocks, true)).toEqual([]);
    expect(trail(blocks, true)).toEqual([["a", "b"]]);
  });
});

describe("a stretch of steps", () => {
  test("isn't cut by a blank passage of any shape", () => {
    expect(trail([tool("a"), blank("g"), tool("b")])).toEqual([["a", "b"]]);
    expect(trail([tool("a"), blank("g", " \t "), tool("b")])).toEqual([
      ["a", "b"],
    ]);
    expect(chat([tool("a"), blank("g")])).toEqual([]);
  });

  test("isn't cut by a chip, which the chat shows", () => {
    const blocks = [tool("a"), chip("v"), tool("b")];
    expect(trail(blocks)).toEqual([["a", "b"]]);
    expect(chat(blocks)).toEqual(["v"]);
  });

  test("is cut by a passage the chat keeps", () => {
    expect(trail([tool("a"), text("s", LONG), tool("b"), text("t")])).toEqual([
      ["a"],
      ["b"],
    ]);
  });

  test("takes in the context put before it, and is named by a row a reload keeps", () => {
    const [stretch] = split([injected("c"), tool("a"), text("t")]).trail;
    expect(stretch).toMatchObject({ kind: "steps", id: "a" });
    expect(split([injected("c")], true).trail[0].id).toBe("c");
  });
});

test("the streaming tail keeps its blank, because it carries the caret", () => {
  expect(chat([tool("a"), blank("t")], true)).toEqual(["t"]);
  expect(chat([tool("a"), blank("t")])).toEqual([]);
});

test("a script's launches count with the turn's own", () => {
  const script: AssistantBlock = {
    kind: "tool",
    id: "s",
    tool: {
      id: "s",
      name: "run_code",
      args: "",
      status: "ok",
      children: [
        {
          id: "c",
          name: "agents_spawn",
          args: "",
          status: "ok",
          agent: "reader",
        },
      ],
    },
  };
  expect(launchCount([launch("a", "finder"), launch("refused"), script])).toBe(
    2,
  );
});

describe("liveToolGroupIds", () => {
  test("names every group with a call in flight, not just the last", () => {
    const groups = groupBlocks([
      tool("a", "web_search", "running"),
      tool("b", "web_fetch", "ok"),
      tool("c", "shell_run_command", "running"),
    ]);
    expect(liveToolGroupIds(groups)).toEqual(new Set(["a", "c"]));
  });

  test("is empty once the batch settles", () => {
    const groups = groupBlocks([
      tool("a", "web_search", "ok"),
      tool("b", "web_fetch", "error"),
    ]);
    expect(liveToolGroupIds(groups).size).toBe(0);
  });
});

describe("runningTools", () => {
  test("collects in-flight calls across the turn, in order", () => {
    // The running call is first and the trailing block isn't one — the case a tail-only
    // read gets wrong.
    expect(
      runningTools([
        tool("a", "web_search", "running"),
        tool("b", "web_fetch", "ok"),
        text("t"),
      ]).map((t) => t.name),
    ).toEqual(["web_search"]);
  });

  test("returns the whole batch when several are out", () => {
    expect(
      runningTools([
        tool("a", "web_search", "running"),
        tool("b", "web_fetch", "running"),
      ]),
    ).toHaveLength(2);
  });

  test("counts a call still preparing its arguments", () => {
    expect(
      runningTools([
        tool("a", "web_search", "preparing"),
        tool("b", "web_fetch", "running"),
      ]),
    ).toHaveLength(2);
  });

  test("is empty for a turn with no tools", () => {
    expect(runningTools([text("t")])).toEqual([]);
    expect(runningTools(undefined)).toEqual([]);
  });
});
