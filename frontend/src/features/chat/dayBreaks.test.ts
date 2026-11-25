import { describe, expect, test } from "bun:test";
import { dayLabel } from "~/lib/format";
import { dayBreaks } from "./dayBreaks";

/** Local noon on a given day, so the day is the same in any zone the suite runs in. */
const at = (y: number, m: number, d: number, h = 12) =>
  new Date(y, m - 1, d, h).toISOString();
const NOW = new Date(2026, 10, 25, 15).getTime();

describe("dayBreaks", () => {
  test("a thread held today has no divider", () => {
    const messages = [
      { id: "a", createdAt: at(2026, 11, 25, 9) },
      { id: "b", createdAt: at(2026, 11, 25, 14) },
    ];
    expect([...dayBreaks(messages, NOW)]).toEqual([]);
  });

  test("an older thread opens with its day and breaks at each change", () => {
    const messages = [
      { id: "a", createdAt: at(2026, 11, 20) },
      { id: "b", createdAt: at(2026, 11, 20, 18) },
      { id: "c", createdAt: at(2026, 11, 24) },
      { id: "d", createdAt: at(2026, 11, 25) },
      { id: "e", createdAt: at(2026, 11, 25, 13) },
    ];
    expect([...dayBreaks(messages, NOW)]).toEqual(["a", "c", "d"]);
  });

  test("an unparseable stamp neither opens nor ends a day", () => {
    const messages = [
      { id: "a", createdAt: at(2026, 11, 24) },
      { id: "b", createdAt: "not a date" },
      { id: "c", createdAt: at(2026, 11, 24, 20) },
    ];
    expect([...dayBreaks(messages, NOW)]).toEqual(["a"]);
  });
});

describe("dayLabel", () => {
  test("names today and yesterday, and writes out anything older", () => {
    expect(dayLabel(at(2026, 11, 25, 1), NOW)).toBe("Today");
    expect(dayLabel(at(2026, 11, 24, 23), NOW)).toBe("Yesterday");
    expect(dayLabel(at(2026, 9, 10), NOW)).toBe("Thu, Sept 10th 2026");
  });
});
