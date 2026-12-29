import { describe, expect, test } from "bun:test";
import { canCreate, matchingLabels, nameProblem } from "./labels";

const LABELS = [
  { id: "1", name: "Clients/Acme" },
  { id: "2", name: "Taxes" },
];

describe("matchingLabels", () => {
  test("finds a label by any part of its name", () => {
    expect(matchingLabels(LABELS, " acme ")).toEqual([LABELS[0]!]);
    expect(matchingLabels(LABELS, "")).toEqual(LABELS);
  });
});

describe("nameProblem", () => {
  test("accepts a new name, and a blank one as not ready yet", () => {
    expect(nameProblem("Receipts", LABELS)).toBe("");
    expect(nameProblem("  ", LABELS)).toBe("");
  });

  test("refuses a taken name, whatever its case", () => {
    expect(nameProblem("taxes", LABELS)).toContain("already a label");
  });

  test("lets a label keep its name or change its case", () => {
    expect(nameProblem("TAXES", LABELS, LABELS[1])).toBe("");
  });

  test("refuses what the mail services would", () => {
    expect(nameProblem("x".repeat(226), LABELS)).toContain("225");
    expect(nameProblem("\\Inbox", LABELS)).toContain("backslash");
    expect(nameProblem("Clients/", LABELS)).toContain("slash");
    expect(nameProblem("Taxes/2026", LABELS, LABELS[1])).toContain("itself");
    expect(nameProblem("Taxes/2026", LABELS)).toBe("");
  });
});

test("a label is offered only for a name that isn't one yet", () => {
  expect(canCreate(LABELS, "acme")).toBe(true);
  expect(canCreate(LABELS, "Taxes ")).toBe(false);
  expect(canCreate(LABELS, " ")).toBe(false);
});
