import { describe, expect, test } from "bun:test";
import { cautionLines, offersGrant } from "./approvalCautions";

describe("an approval's cautions", () => {
  test("a once-only call offers no standing grant", () => {
    expect(offersGrant({ guard: "reads your mail" })).toBe(false);
  });

  test("any other call does", () => {
    expect(offersGrant({})).toBe(true);
  });

  test("the once-only line states the reason", () => {
    expect(cautionLines({ guard: "reads your mail" })).toEqual([
      { label: "Always asks", reason: "reads your mail" },
    ]);
  });

  test("an ordinary approval prints nothing", () => {
    expect(cautionLines({})).toEqual([]);
  });
});
