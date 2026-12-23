import { afterEach, beforeEach, describe, expect, test } from "bun:test";
import type { LostDate, Occurrence, StoredEvent } from "./model";
import {
  changedAlone,
  lostDatesDetail,
  occurrenceNote,
  oneOrAll,
  repeatsLabel,
  seriesNote,
} from "./series";

const date: Occurrence = {
  id: "e@2020-06-15",
  eventId: "e",
  calendarId: "c",
  title: "Rent",
  start: "2020-06-15T00:00:00Z",
  end: "2020-06-16T00:00:00Z",
  allDay: true,
  recurrence: "weekly",
  recurring: true,
  originalStart: "2020-06-15T00:00:00Z",
  changed: true,
};
const series: StoredEvent = {
  ...date,
  id: "e",
  start: "2020-06-01T00:00:00Z",
  changedDates: 0,
};
const invited = { ...series, recurrence: "none" as const, changedDates: 2 };

test("editing asks about the date that was opened and the whole series", () => {
  expect(oneOrAll("Edit", date, series)).toBe(
    "Edit only the occurrence on June 15 2020, or the whole series that began on June 1 2020?",
  );
  expect(oneOrAll("Edit", date, invited)).toBe(
    "Edit only the occurrence on June 15 2020, or all 2 dates of its series that are here?",
  );
});

test("the editor says how far a save reaches", () => {
  const whole =
    "This changes every event in the series. The dates below are the first one's.";
  expect(occurrenceNote(date)).toBe(
    "This changes only the occurrence on June 15 2020. The rest of the series stays as it is.",
  );
  expect(seriesNote(series)).toBe(whole);
  expect(seriesNote({ ...series, changedDates: 1 })).toBe(
    `${whole} 1 date changed on its own keeps its changes.`,
  );
  expect(seriesNote({ ...series, changedDates: 3 })).toBe(
    `${whole} 3 dates changed on their own keep their changes.`,
  );
  expect(seriesNote(invited)).toBe(whole);
});

test("dates here without their series don't read as changed or as single events", () => {
  expect(changedAlone(date)).toBe(true);
  expect(changedAlone({ ...date, changed: false })).toBe(false);
  const loose = { ...date, recurrence: "none" as const };
  expect(changedAlone(loose)).toBe(false);
  expect(repeatsLabel(loose)).toBe("Some dates of a series");
  const single = { ...loose, recurring: false };
  expect(changedAlone(single)).toBe(false);
  expect(repeatsLabel(single)).toBe("Doesn't repeat");
});

const lost = (start: string, allDay = false): LostDate => ({
  originalStart: "2020-01-01T00:00:00Z",
  start,
  allDay,
});

describe.each([
  ["America/Puerto_Rico", "June 9 2020", "8:00 PM", "9:30 PM"],
  ["Europe/Madrid", "June 10 2020", "2:00 AM", "3:30 AM"],
])("dates that would go, in %s", (zone, day, first, second) => {
  const hostZone = process.env.TZ;
  beforeEach(() => {
    process.env.TZ = zone;
  });
  afterEach(() => {
    if (hostZone === undefined) delete process.env.TZ;
    else process.env.TZ = hostZone;
  });

  test("are named by the day each shows on here", () => {
    expect(lostDatesDetail([lost("2020-06-10T00:00:00Z")])).toBe(
      `The new schedule has no place for ${day}, which was changed on its own. Saving deletes that date. This can't be undone.`,
    );
    expect(
      lostDatesDetail([
        lost("2020-06-10T00:00:00Z"),
        lost("2020-09-10T00:00:00Z", true),
        lost("2020-10-01T12:00:00Z"),
      ]),
    ).toBe(
      `The new schedule has no place for ${day}, Sept 10 2020 and Oct 1 2020, which were changed on their own. Saving deletes those dates. This can't be undone.`,
    );
  });

  test("on one day are told apart by their times, earliest first", () => {
    expect(
      lostDatesDetail([
        lost("2020-06-10T01:30:00Z"),
        lost("2020-06-10T00:00:00Z"),
      ]),
    ).toContain(
      `no place for ${day} at ${first} and ${day} at ${second}, which`,
    );
  });
});
