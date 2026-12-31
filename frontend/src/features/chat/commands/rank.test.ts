import { describe, expect, test } from "bun:test";
import {
  groupCommands,
  invocationName,
  rankCommands,
  resolveTyped,
  sentToken,
} from "./rank";
import type { Command, CommandGroup } from "./model";

function cmd(over: Partial<Command> & { name: string }): Command {
  return {
    qualifiedName: `agent:${over.name}`,
    group: "agent",
    title: over.name,
    description: "",
    argumentHint: null,
    kind: "prompt",
    actionId: null,
    actionArgument: null,
    shadowedBy: null,
    ...over,
  };
}

/** Ordered to **fight** the ranking: `review` is a name-prefix on the third row, a
 *  name-substring on the second, and only a description match on the first — so
 *  declaration order gives the wrong answer for every bucket. */
const ROWS: Command[] = [
  cmd({
    name: "compact",
    description: "fold this thread before you review it",
  }),
  cmd({ name: "pre-review", title: "Pre-review" }),
  cmd({ name: "reviewer", title: "Reviewer" }),
  cmd({ name: "worker", title: "Review-free worker" }),
];

describe("rankCommands", () => {
  test("a name prefix beats a name substring", () => {
    const names = rankCommands("review", ROWS).map((c) => c.name);
    expect(names.indexOf("reviewer")).toBeLessThan(names.indexOf("pre-review"));
  });

  test("a name substring beats a title match", () => {
    const names = rankCommands("review", ROWS).map((c) => c.name);
    expect(names.indexOf("pre-review")).toBeLessThan(names.indexOf("worker"));
  });

  test("a title match beats a description-only match", () => {
    const names = rankCommands("review", ROWS).map((c) => c.name);
    expect(names.indexOf("worker")).toBeLessThan(names.indexOf("compact"));
  });

  test("a command is counted once, by its strongest field", () => {
    // `reviewer` matches on name AND title; it must not appear twice.
    expect(
      rankCommands("review", ROWS).filter((c) => c.name === "reviewer"),
    ).toHaveLength(1);
  });

  test("an empty query is the whole catalog, in declared order", () => {
    expect(rankCommands("", ROWS)).toEqual(ROWS);
    expect(rankCommands("   ", ROWS)).toEqual(ROWS);
  });

  test("matching is case-insensitive", () => {
    expect(rankCommands("REVIEWER", ROWS)[0]!.name).toBe("reviewer");
  });

  test("no match is an empty list, not the catalog", () => {
    expect(rankCommands("zzz", ROWS)).toEqual([]);
  });
});

describe("groupCommands", () => {
  // Declared out of order, so a group list that merely preserved input order would
  // give the same answer as one that sorts — and would be wrong.
  const GROUPS: CommandGroup[] = [
    { id: "agent", label: "Sub-agents", order: 2 },
    { id: "action", label: "This thread", order: 0 },
  ];
  const ROWS_BY_GROUP: Command[] = [
    cmd({ name: "reviewer", group: "agent" }),
    cmd({ name: "compact", group: "action" }),
  ];

  test("headings follow the backend's declared order, not the ranking", () => {
    expect(groupCommands(ROWS_BY_GROUP, GROUPS).map((g) => g.id)).toEqual([
      "action",
      "agent",
    ]);
  });

  test("a group with nothing left in it is dropped", () => {
    const only = ROWS_BY_GROUP.filter((c) => c.group === "action");
    expect(groupCommands(only, GROUPS).map((g) => g.id)).toEqual(["action"]);
  });

  test("a row whose group is not declared is left out rather than orphaned", () => {
    const stray = [cmd({ name: "x", group: "workflow" })];
    expect(groupCommands(stray, GROUPS)).toEqual([]);
  });
});

describe("rankCommands and the qualified name", () => {
  test("a qualified name the operator types finds its row", () => {
    // It is what `pick` writes for a shadowed row, and the only way to type one.
    const rows = [cmd({ name: "reviewer", shadowedBy: "skill:reviewer" })];
    expect(rankCommands("agent:rev", rows).map((c) => c.name)).toEqual([
      "reviewer",
    ]);
    expect(rankCommands("agent:reviewer", rows).map((c) => c.name)).toEqual([
      "reviewer",
    ]);
  });

  test("a command's own name outranks a source label many rows share", () => {
    // Declared with the qualified match first, so input order gives the wrong answer.
    const rows = [
      cmd({ name: "notes", qualifiedName: "skill:notes", group: "skill" }),
      cmd({
        name: "skill",
        qualifiedName: "workflow:skill",
        group: "workflow",
      }),
    ];
    expect(rankCommands("skill", rows).map((c) => c.name)).toEqual([
      "skill",
      "notes",
    ]);
  });
});

describe("invocationName", () => {
  test("an unshadowed command goes by its bare name", () => {
    expect(invocationName(cmd({ name: "reviewer" }))).toBe("reviewer");
  });

  test("a shadowed command goes by its qualified name", () => {
    // Otherwise picking the row that was *shown* would run the one that won the name.
    const shadowed = cmd({ name: "reviewer", shadowedBy: "skill:reviewer" });
    expect(invocationName(shadowed)).toBe("agent:reviewer");
  });
});

describe("sentToken", () => {
  test("the command a message was sent with, as the text names it", () => {
    expect(sentToken("/reviewer the auth", "reviewer")).toBe("/reviewer");
    expect(sentToken("/agent:reviewer x", "agent:reviewer")).toBe(
      "/agent:reviewer",
    );
    expect(sentToken("/reviewer x", "agent:reviewer")).toBe("/reviewer");
  });

  test("nothing for a path, a longer name, or a message sent with no command", () => {
    expect(sentToken("/etc/hosts is wrong", undefined)).toBeUndefined();
    expect(sentToken("/reviewers x", "reviewer")).toBeUndefined();
    expect(sentToken("ask /reviewer", "reviewer")).toBeUndefined();
  });
});

describe("resolveTyped — a command written without the menu", () => {
  const level = cmd({
    name: "level",
    kind: "action",
    actionId: "permission-level",
  });
  const winner = cmd({ name: "reviewer", qualifiedName: "skill:reviewer" });
  const loser = cmd({ name: "reviewer", shadowedBy: "skill:reviewer" });
  const rows = [level, loser, winner];

  test("an exact name at the head of the message resolves, argument and all", () => {
    expect(resolveTyped("/level auto", rows)).toEqual({
      command: level,
      name: "level",
    });
    expect(resolveTyped("  /level", rows)?.command).toBe(level);
  });

  test("a bare name belongs to the row that won it", () => {
    expect(resolveTyped("/reviewer the auth", rows)?.command).toBe(winner);
  });

  test("a qualified name reaches the shadowed row on purpose", () => {
    expect(resolveTyped("/agent:reviewer x", rows)).toEqual({
      command: loser,
      name: "agent:reviewer",
    });
  });

  test("a prefix, an unknown name, or a slash mid-text resolves to nothing", () => {
    expect(resolveTyped("/lev auto", rows)).toBeNull();
    expect(resolveTyped("/foo bar", rows)).toBeNull();
    expect(resolveTyped("set /level auto", rows)).toBeNull();
    expect(resolveTyped("/", rows)).toBeNull();
  });
});
