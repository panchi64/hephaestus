import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import {
  formChanged,
  formFromEvent,
  formProblem,
  moveStart,
  newEventForm,
  setAllDay,
  toNewEvent,
  toPatch,
} from "./eventForm";
import type { CalendarEvent } from "./model";

const hostZone = process.env.TZ;

const stored = (over: Partial<CalendarEvent> = {}): CalendarEvent => ({
  id: "e",
  eventId: "e",
  calendarId: "c",
  title: "Standup",
  start: "2026-12-23T01:30:20Z",
  end: "2026-12-23T02:30:20Z",
  allDay: false,
  recurrence: "none",
  recurring: false,
  ...over,
});

const holiday = stored({
  start: "2026-12-25T00:00:00Z",
  end: "2026-12-27T00:00:00Z",
  allDay: true,
});

describe.each(["America/Puerto_Rico", "Europe/Madrid"])("in %s", (zone) => {
  beforeEach(() => {
    process.env.TZ = zone;
  });
  afterEach(() => {
    if (hostZone === undefined) delete process.env.TZ;
    else process.env.TZ = hostZone;
  });

  test("a new title alone sends no times, rule or zone", () => {
    for (const evt of [
      stored(),
      stored({ recurrence: "custom", recurring: true }),
      holiday,
    ]) {
      const from = formFromEvent(evt);
      expect(toPatch(from, { ...from, title: "Renamed" }, zone)).toEqual({
        title: "Renamed",
      });
    }
  });

  test("an all-day event shows its last day and is stored with the day after", () => {
    const from = formFromEvent(holiday);
    expect([from.startDay, from.endDay]).toEqual(["2026-12-25", "2026-12-26"]);
    expect(toPatch(from, { ...from, endDay: "2026-12-31" }, zone)).toEqual({
      end: "2027-01-01T00:00:00.000Z",
    });
    expect(toNewEvent(from, zone)).toMatchObject({
      start: "2026-12-25T00:00:00.000Z",
      end: "2026-12-27T00:00:00.000Z",
      allDay: true,
    });
  });

  test("a new start brings the end along, even one that didn't change", () => {
    const from = formFromEvent(stored());
    const startTime = from.startTime.replace(":30", ":00");
    expect(toPatch(from, { ...from, startTime }, zone)).toEqual({
      start: "2026-12-23T01:00:00.000Z",
      end: "2026-12-23T02:30:00.000Z",
    });
  });

  test("a time is stored as the instant on the operator's clock", () => {
    const form = {
      ...newEventForm(new Date(2026, 11, 22), new Date(2026, 5, 1), "c"),
      title: "Late",
      startTime: "21:30",
      endTime: "22:30",
    };
    expect(toNewEvent(form, zone).start).toBe(
      new Date(2026, 11, 22, 21, 30).toISOString(),
    );
  });

  test("switching all day off sends both times and the zone they are in", () => {
    const from = formFromEvent(holiday);
    const patch = toPatch(from, { ...from, allDay: false }, zone);
    expect(patch).toEqual({
      allDay: false,
      start: new Date(2026, 11, 25, 9).toISOString(),
      end: new Date(2026, 11, 26, 10).toISOString(),
      timezone: zone,
    });
  });

  test("the hidden times of an all-day event are not a change", () => {
    const from = formFromEvent(holiday);
    const touched = { ...from, startTime: "13:00" };
    expect(formChanged(from, touched)).toBe(false);
    expect(toPatch(from, touched, zone)).toEqual({});
    expect(formChanged(from, { ...from, allDay: false })).toBe(true);
  });
});

test("Madrid's skipped hour still leaves an event an hour long", () => {
  process.env.TZ = "Europe/Madrid";
  try {
    const form = moveStart(
      newEventForm(new Date(2026, 2, 29), new Date(2026, 0, 1), "c"),
      { startTime: "01:30" },
    );
    const { start, end } = toNewEvent({ ...form, title: "x" }, "Europe/Madrid");
    expect(start).toBe("2026-03-29T00:30:00.000Z");
    expect(end).toBe("2026-03-29T01:30:00.000Z");
  } finally {
    if (hostZone === undefined) delete process.env.TZ;
    else process.env.TZ = hostZone;
  }
});

describe("newEventForm", () => {
  const now = new Date(2026, 11, 22, 14, 10);

  test("starts in the morning of a clicked day, for an hour", () => {
    expect(newEventForm(new Date(2026, 11, 24), now, "c")).toMatchObject({
      startDay: "2026-12-24",
      startTime: "09:00",
      endDay: "2026-12-24",
      endTime: "10:00",
    });
  });

  test("starts at the next hour today, and never leaves the day", () => {
    expect(newEventForm(now, now, "c").startTime).toBe("15:00");
    const late = new Date(2026, 11, 22, 23, 40);
    expect(newEventForm(late, late, "c")).toMatchObject({
      startDay: "2026-12-22",
      startTime: "23:00",
      endDay: "2026-12-23",
      endTime: "00:00",
    });
  });
});

describe("moveStart", () => {
  const form = newEventForm(new Date(2026, 11, 24), new Date(2026, 5, 1), "c");

  test("keeps the event's length", () => {
    const long = { ...form, endTime: "11:30" };
    expect(moveStart(long, { startTime: "22:00" })).toMatchObject({
      endDay: "2026-12-25",
      endTime: "00:30",
    });
    expect(moveStart(long, { startDay: "2027-01-02" })).toMatchObject({
      endDay: "2027-01-02",
      endTime: "11:30",
    });
  });

  test("leaves the end alone while the start is blank, then puts it after", () => {
    const blank = moveStart(form, { startDay: "" });
    expect(blank.endDay).toBe("2026-12-24");
    expect(moveStart(blank, { startDay: "2026-12-30" })).toMatchObject({
      endDay: "2026-12-30",
      endTime: "10:00",
    });
  });
});

describe("setAllDay", () => {
  const late = new Date(2026, 11, 22, 22, 30);
  const form = newEventForm(late, late, "c");

  test("an event ending at midnight is on one day, and comes back as it was", () => {
    const allDay = setAllDay(form, true);
    expect([allDay.startDay, allDay.endDay]).toEqual([
      "2026-12-22",
      "2026-12-22",
    ]);
    expect(toNewEvent(allDay, "UTC").end).toBe("2026-12-23T00:00:00.000Z");
    expect(setAllDay(allDay, false)).toEqual(form);
  });

  test("a new first day keeps it one day long", () => {
    const moved = moveStart(setAllDay(form, true), { startDay: "2026-12-25" });
    expect(moved.endDay).toBe("2026-12-25");
    expect(setAllDay(moved, false)).toMatchObject({
      startTime: "23:00",
      endDay: "2026-12-26",
      endTime: "00:00",
    });
  });

  test("the last day is never before the first", () => {
    const empty = { ...form, startTime: "00:00", endDay: form.startDay };
    expect(setAllDay(empty, true).endDay).toBe(form.startDay);
  });

  test("an event ending during a day keeps that day", () => {
    const overnight = { ...form, endTime: "01:00" };
    expect(setAllDay(overnight, true).endDay).toBe("2026-12-23");
    expect(setAllDay(setAllDay(overnight, true), false)).toEqual(overnight);
  });
});

describe("formProblem", () => {
  const form = {
    ...newEventForm(new Date(2026, 11, 24), new Date(2026, 5, 1), "c"),
    title: "x",
  };

  test.each([
    [{}, null],
    [{ title: "  " }, "Give the event a title"],
    [{ calendarId: "" }, "Choose a calendar"],
    [{ startDay: "" }, "Set when the event starts"],
    [{ endTime: "" }, "Set when the event ends"],
    [{ endTime: "08:00" }, "The event ends before it starts"],
    [{ endTime: "08:00", allDay: true }, null],
    [{ endDay: "2026-12-23", allDay: true }, "The event ends before it starts"],
  ])("%p gives %p", (change, problem) => {
    expect(formProblem({ ...form, ...change })).toBe(problem);
  });
});

describe("the repeat rule in a patch", () => {
  const from = formFromEvent(stored({ recurrence: "weekly", recurring: true }));

  test("is cleared, replaced, or left out", () => {
    expect(toPatch(from, { ...from, recurrence: "none" }, "UTC")).toEqual({
      clearRrule: true,
    });
    expect(toPatch(from, { ...from, recurrence: "daily" }, "UTC")).toEqual({
      rrule: "FREQ=DAILY",
    });
  });

  test("brings the operator's zone when a single event starts to repeat", () => {
    const single = formFromEvent(stored());
    expect(
      toPatch(single, { ...single, recurrence: "daily" }, "Europe/Madrid"),
    ).toEqual({ rrule: "FREQ=DAILY", timezone: "Europe/Madrid" });
  });
});
