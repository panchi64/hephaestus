import { describe, expect, test } from "bun:test";
import { toItem } from "./menuItem";
import type { Command } from "./model";

const cmd = (over: Partial<Command> = {}): Command => ({
  name: "reviewer",
  qualifiedName: "agent:reviewer",
  group: "agent",
  title: "Reviewer",
  description: "Reads work already done.",
  argumentHint: "the brief",
  kind: "prompt",
  actionId: null,
  actionArgument: null,
  shadowedBy: null,
  ...over,
});

describe("toItem", () => {
  test("a row shows its source's glyph, its description and its hint", () => {
    expect(toItem(cmd())).toEqual({
      id: "cmd-agent:reviewer",
      icon: "agents",
      label: "reviewer",
      detail: "Reads work already done.",
      meta: undefined,
      hint: "the brief",
    });
  });

  test("a shadowed row says what outranks it, and keeps its hint", () => {
    const item = toItem(cmd({ shadowedBy: "skill:reviewer" }));
    expect(item.meta).toBe("also skill:reviewer");
    expect(item.hint).toBe("the brief");
  });

  test("a source this build doesn't know still gets a glyph", () => {
    expect(toItem(cmd({ group: "later" })).icon).toBe("dot");
  });
});
