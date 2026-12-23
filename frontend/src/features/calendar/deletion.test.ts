import { expect, test } from "bun:test";
import { deletionDetail } from "./deletion";
import type { Calendar, CalendarEvent, StoredEvent } from "./model";

const occurrence: CalendarEvent = {
  id: "e@2020-06-15",
  eventId: "e",
  calendarId: "c",
  title: "Rent",
  start: "2020-06-15T00:00:00Z",
  end: "2020-06-16T00:00:00Z",
  allDay: true,
  recurrence: "weekly",
  recurring: true,
};
const series: StoredEvent = {
  ...occurrence,
  id: "e",
  start: "2020-06-01T00:00:00Z",
  changedDates: 0,
};
const linked: Calendar = {
  id: "c",
  name: "Work",
  tone: "nominal",
  synced: true,
  readOnly: false,
};

test("a series names both the occurrence and the date it began", () => {
  expect(deletionDetail(occurrence, series, undefined)).toBe(
    "Delete only the occurrence on June 15 2020, or the whole series that began on June 1 2020? This can't be undone.",
  );
});

test("the server's copy is mentioned only for a linked calendar", () => {
  expect(deletionDetail(occurrence, series, linked)).toContain(
    "Whichever you choose is deleted from the calendar's server too. If other people are invited, the server may tell them.",
  );
  expect(deletionDetail(occurrence, undefined, linked)).toBe(
    "It is deleted from the calendar's server too. If other people are invited, the server may tell them. This can't be undone.",
  );
  expect(
    deletionDetail(occurrence, undefined, { ...linked, synced: false }),
  ).toBe("This can't be undone.");
});
