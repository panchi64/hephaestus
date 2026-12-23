import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import {
  addMonths,
  eventDays,
  eventsByDay,
  eventsInMonth,
  monthGrid,
  monthWindow,
  startTimeOn,
  upcomingEvents,
} from "./days";
import type { CalendarEvent } from "./model";

const hostZone = process.env.TZ;

function inZone(zone: string): void {
  beforeEach(() => {
    process.env.TZ = zone;
  });
  afterEach(() => {
    if (hostZone === undefined) delete process.env.TZ;
    else process.env.TZ = hostZone;
  });
}

const event = (
  title: string,
  start: string,
  end: string,
  allDay = false,
): CalendarEvent => ({
  id: title,
  eventId: title,
  calendarId: "c",
  title,
  start,
  end,
  allDay,
  recurrence: "none",
  recurring: false,
});

/** An all-day event from `first` up to, and not on, `end`. */
const allDay = (first: string, end: string): CalendarEvent =>
  event("all day", `${first}T00:00:00Z`, `${end}T00:00:00Z`, true);

/** The days a month's grid shows an event on, as `month/day`. */
function shownOn(evt: CalendarEvent, month: Date): string[] {
  const days = monthGrid(month);
  const placed = eventsByDay([evt], days);
  return days
    .filter((day) => placed.get(day.getTime())!.length > 0)
    .map((day) => `${day.getMonth() + 1}/${day.getDate()}`);
}

describe.each([
  ["America/Puerto_Rico", "2026-12-23T01:30:00Z", "2026-12-23T02:30:00Z"],
  ["Europe/Madrid", "2026-12-22T20:30:00Z", "2026-12-22T21:30:00Z"],
])("in %s", (zone, start, end) => {
  inZone(zone);
  const december = () => new Date(2026, 11, 1);

  test("an event at 9:30 PM is on its own day", () => {
    const evt = event("late", start, end);
    expect(shownOn(evt, december())).toEqual(["12/22"]);
    expect(startTimeOn(evt, new Date(2026, 11, 22))).toBe("9:30 PM");
  });

  test("an all-day event keeps its date, its stored end left out", () => {
    const day = allDay("2026-12-25", "2026-12-26");
    const trip = allDay("2026-12-24", "2026-12-27");
    expect(shownOn(day, december())).toEqual(["12/25"]);
    expect(shownOn(trip, december())).toEqual(["12/24", "12/25", "12/26"]);
    expect(startTimeOn(day, new Date(2026, 11, 25))).toBeNull();
  });

  test("an all-day event on the 1st counts in its month only", () => {
    const evt = allDay("2026-12-01", "2026-12-02");
    expect(eventsInMonth([evt], december())).toHaveLength(1);
    expect(eventsInMonth([evt], new Date(2026, 10, 1))).toHaveLength(0);
  });

  test("a timed event is on every day it touches, but not one it ends at midnight of", () => {
    const at = (d: number, h: number) => new Date(2026, 11, d, h).toISOString();
    expect(shownOn(event("a", at(10, 22), at(12, 1)), december())).toEqual([
      "12/10",
      "12/11",
      "12/12",
    ]);
    expect(shownOn(event("b", at(10, 22), at(11, 0)), december())).toEqual([
      "12/10",
    ]);
    expect(shownOn(event("c", at(10, 0), at(10, 0)), december())).toEqual([
      "12/10",
    ]);
  });

  test("a day lists all-day events before that day's timed ones", () => {
    const morning = event(
      "m",
      new Date(2026, 11, 25, 0, 0).toISOString(),
      new Date(2026, 11, 25, 1, 0).toISOString(),
    );
    const day = new Date(2026, 11, 25);
    const placed = eventsByDay(
      [morning, allDay("2026-12-25", "2026-12-26")],
      [day],
    );
    expect(placed.get(day.getTime())!.map((e) => e.title)).toEqual([
      "all day",
      "m",
    ]);
  });

  test("today's all-day event is upcoming until the local day ends", () => {
    const evt = allDay("2026-12-25", "2026-12-26");
    const lastMinute = new Date(2026, 11, 25, 23, 59).getTime();
    expect(upcomingEvents([evt], lastMinute, 5)).toHaveLength(1);
    expect(upcomingEvents([evt], lastMinute + 60_000, 5)).toHaveLength(0);
  });
});

describe("across Madrid's clock changes", () => {
  inZone("Europe/Madrid");

  test.each([
    [2026, 2, 29],
    [2026, 9, 25],
  ])("the grid for %i-%i has each day once", (year, month, change) => {
    const days = monthGrid(new Date(year, month, 1));
    expect(days.length % 7).toBe(0);
    expect(days[0].getDay()).toBe(1);
    expect(new Set(days.map((d) => d.toDateString())).size).toBe(days.length);
    expect(days.every((d) => d.getHours() === 0)).toBe(true);
    expect(days.some((d) => d.getDate() === change)).toBe(true);
  });

  test("events either side of the change stay on their day", () => {
    const march = new Date(2026, 2, 1);
    // 23:30 on the 28th at UTC+1, then 23:30 on the 29th at UTC+2.
    const before = event("b", "2026-03-28T22:30:00Z", "2026-03-28T22:45:00Z");
    const after = event("a", "2026-03-29T21:30:00Z", "2026-03-29T21:45:00Z");
    expect(shownOn(before, march)).toEqual(["3/28"]);
    expect(shownOn(after, march)).toEqual(["3/29"]);
    expect(shownOn(allDay("2026-03-29", "2026-03-30"), march)).toEqual([
      "3/29",
    ]);
  });
});

test("the loaded window covers the grid", () => {
  for (const n of Array.from({ length: 24 }, (_, i) => i)) {
    const month = addMonths(new Date(2026, 0, 1), n);
    const days = monthGrid(month);
    const { start, end } = monthWindow(month);
    expect(days[0].getTime()).toBeGreaterThan(Date.parse(start) + 86_400_000);
    expect(days.at(-1)!.getTime()).toBeLessThan(Date.parse(end) - 86_400_000);
  }
});

test("times that don't parse place nothing", () => {
  const evt = event("x", "nope", "nope");
  expect(eventDays(evt)).toBeNull();
  expect(eventsInMonth([evt], new Date(2026, 0, 1))).toEqual([]);
});
