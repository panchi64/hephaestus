import { describe, expect, test } from "bun:test";
import { recurrenceOptions, toRecurrence, toRrule } from "./recurrence";

describe("toRecurrence", () => {
  test("reads back every rule the picker writes", () => {
    for (const { value } of recurrenceOptions("none"))
      expect(toRecurrence(toRrule(value) ?? null)).toBe(value);
  });

  test.each([
    "FREQ=WEEKLY;INTERVAL=2",
    "FREQ=WEEKLY;COUNT=6",
    "FREQ=DAILY;UNTIL=20261231T000000Z",
    "FREQ=WEEKLY;BYDAY=TU",
    "FREQ=MONTHLY;BYMONTHDAY=15",
    "FREQ=YEARLY",
  ])("%s is custom, not the nearest choice", (rrule) => {
    expect(toRecurrence(rrule)).toBe("custom");
  });

  test("ignores part order and parts that change nothing", () => {
    expect(toRecurrence("RRULE:BYDAY=MO,TU,WE,TH,FR;WKST=MO;FREQ=WEEKLY")).toBe(
      "weekdays",
    );
    expect(toRecurrence("FREQ=DAILY;INTERVAL=1")).toBe("daily");
  });
});

test("custom is offered only to an event that has it", () => {
  const values = (current: "none" | "custom") =>
    recurrenceOptions(current).map((o) => o.value);
  expect(values("none")).not.toContain("custom");
  expect(values("custom")).toContain("custom");
});
