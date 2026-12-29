import { expect, test } from "bun:test";
import { fitTags } from "./fitTags";

const fit = (widths: number[], available: number) =>
  fitTags(widths, 4, 20, available);

test("everything shows when it fits exactly, with no room kept for a count", () => {
  expect(fit([40, 40], 84)).toBe(2);
  expect(fit([40], 40)).toBe(1);
  expect(fit([], 0)).toBe(0);
});

test("one that doesn't fit gives way to the count, which needs room of its own", () => {
  expect(fit([40, 40], 83)).toBe(1);
  expect(fit([30, 30, 30], 90)).toBe(2);
  // Two would fit alone, but not beside the count.
  expect(fit([30, 30, 30], 80)).toBe(1);
});

test("a first tag wider than the line leaves only the count", () => {
  expect(fit([200, 10], 100)).toBe(0);
  expect(fit([200], 100)).toBe(0);
});
