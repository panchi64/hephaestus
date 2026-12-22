import { afterEach, beforeEach, describe, expect, it } from "bun:test";
import {
  calendarDay,
  clockTime,
  clockTimeSeconds,
  compactAge,
  date,
  dateTime,
  dayLabel,
  localDay,
  longTimestamp,
  met,
  monthHeading,
  parseInstant,
  relativeTime,
  shortDate,
  weekdayDate,
} from "./time";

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

describe("local time in America/Puerto_Rico", () => {
  inZone("America/Puerto_Rico");
  // 21:30 on the 22nd here, already the 23rd in UTC.
  const late = "2026-12-23T01:30:05";
  const now = new Date("2026-12-23T12:00:00Z");

  it("keeps an evening instant on its local day", () => {
    expect(clockTime(late)).toBe("9:30 PM");
    expect(clockTimeSeconds(late)).toBe("9:30:05 PM");
    expect(dateTime(late)).toBe("Dec 22 2026, 9:30 PM");
    expect(shortDate(late, now)).toBe("Dec 22");
    expect(weekdayDate(late)).toBe("Tue, Dec 22");
    expect(longTimestamp(late)).toBe("Tue, Dec 22nd 2026 @ 9:30 PM");
    expect(dayLabel(late, now.getTime())).toBe("Yesterday");
  });

  it("adds the year to a date outside the current one", () => {
    expect(shortDate("2025-03-04T12:00:00Z", now)).toBe("Mar 4 2025");
    expect(monthHeading(new Date(2025, 2, 4), now)).toBe("March 2025");
    expect(monthHeading(new Date(2026, 2, 4), now)).toBe("March");
  });

  it("accepts a Date", () => {
    expect(clockTime(new Date("2026-12-23T01:30:00Z"))).toBe("9:30 PM");
  });
});

describe("local time in Europe/Madrid", () => {
  inZone("Europe/Madrid");

  it("reads the same instant on the next day", () => {
    expect(dateTime("2026-12-23T01:30:00Z")).toBe("Dec 23 2026, 2:30 AM");
    expect(dateTime("2026-12-22T21:30:00+01:00")).toBe("Dec 22 2026, 9:30 PM");
  });

  it("follows the offset across a DST change", () => {
    expect(clockTime("2026-03-29T00:59:00Z")).toBe("1:59 AM");
    expect(clockTime("2026-03-29T01:00:00Z")).toBe("3:00 AM");
    expect(shortDate("2026-10-24T22:30:00Z", new Date(2026, 0, 1))).toBe(
      "Oct 25",
    );
  });

  it("counts an age in elapsed time, not wall-clock time", () => {
    // 02:00 to 03:00 local is skipped, so these are one hour apart.
    expect(
      compactAge("2026-03-29T00:30:00Z", new Date("2026-03-29T01:30:00Z")),
    ).toBe("1h");
  });
});

describe.each([
  ["America/Puerto_Rico", 24],
  ["Europe/Madrid", 25],
  ["Pacific/Kiritimati", 25],
])("calendar days in %s", (zone, localDayOfNoonUtc) => {
  inZone(zone);
  const now = new Date("2026-06-01T12:00:00Z");

  it("reads a date-only string as that day", () => {
    expect(shortDate("2026-12-25", now)).toBe("Dec 25");
    expect(dateTime("2026-12-25")).toBe("Dec 25 2026, 12:00 AM");
    expect(date("2026-12-25")).toBe("2026-12-25");
    expect(calendarDay("2026-12-25")).toEqual(new Date(2026, 11, 25));
  });

  it("keeps a UTC-midnight day, with or without the Z", () => {
    for (const iso of ["2026-12-25T00:00:00Z", "2026-12-25T00:00:00"])
      expect(calendarDay(iso)).toEqual(new Date(2026, 11, 25));
    expect(calendarDay("nope")).toBeNull();
  });

  it("puts an ordinary instant on its local day", () => {
    // 12:00 UTC on the 24th is the 25th from UTC+12 on; 23:00 UTC reaches Madrid's 25th.
    const iso =
      zone === "Europe/Madrid"
        ? "2026-12-24T23:00:00Z"
        : "2026-12-24T12:00:00Z";
    expect(localDay(iso)).toEqual(new Date(2026, 11, localDayOfNoonUtc));
    expect(localDay("nope")).toBeNull();
  });
});

describe("longTimestamp", () => {
  const local = (month: number, day: number, h = 12, min = 0) =>
    new Date(2026, month, day, h, min).toISOString();

  it("writes the stamp out in full", () => {
    expect(longTimestamp(local(8, 10, 21, 3))).toBe(
      "Thu, Sept 10th 2026 @ 9:03 PM",
    );
  });

  it("spells the months the way the product writes them", () => {
    expect(longTimestamp(local(5, 1))).toContain("June");
    expect(longTimestamp(local(6, 1))).toContain("July");
    expect(longTimestamp(local(8, 1))).toContain("Sept");
  });

  it("takes th for the teens and the matching suffix elsewhere", () => {
    const day = (n: number) => longTimestamp(local(0, n)).split(" ")[2];
    expect([1, 2, 3, 4, 11, 12, 13, 21, 22, 23, 31].map(day)).toEqual([
      "1st",
      "2nd",
      "3rd",
      "4th",
      "11th",
      "12th",
      "13th",
      "21st",
      "22nd",
      "23rd",
      "31st",
    ]);
  });

  it("puts midnight and noon on 12", () => {
    expect(clockTime(local(0, 1, 0, 5))).toBe("12:05 AM");
    expect(clockTime(local(0, 1, 12, 5))).toBe("12:05 PM");
    expect(clockTime(local(0, 1, 9, 3))).toBe("9:03 AM");
  });

  it("hands back unparseable input", () => {
    expect(longTimestamp("not a date")).toBe("not a date");
    expect(dateTime("")).toBe("");
    expect(shortDate("nope")).toBe("nope");
    expect(clockTime(new Date(NaN))).toBe("");
  });
});

describe("ages", () => {
  const now = new Date("2026-06-10T09:00:00Z");
  const ago = (ms: number) => new Date(now.getTime() - ms).toISOString();
  const HOUR = 3_600_000;
  const DAY = 24 * HOUR;

  it("rounds down in both forms", () => {
    expect(relativeTime(ago(15 * DAY + 23 * HOUR), now)).toBe("15D AGO");
    expect(compactAge(ago(15 * DAY + 23 * HOUR), now)).toBe("15d");
    expect(relativeTime(ago(2 * HOUR - 1000), now)).toBe("1H AGO");
    expect(relativeTime(ago(59_999), now)).toBe("NOW");
    expect(compactAge(ago(59_999), now)).toBe("now");
  });

  it("reads a future instant as how long until", () => {
    expect(relativeTime("2026-06-10T09:30:00Z", now)).toBe("IN 30M");
    expect(relativeTime("2026-06-13T09:00:00Z", now)).toBe("IN 3D");
  });

  it("has no compact age for junk", () => {
    expect(compactAge("not a date", now)).toBeUndefined();
  });
});

describe("met", () => {
  const SEC = 1000;
  const MIN = 60 * SEC;
  const HOUR = 60 * MIN;

  it("always renders all three fields, zero-padded", () => {
    expect(met(0)).toBe("00:00:00");
    expect(met(9 * MIN + 9 * SEC)).toBe("00:09:09");
    expect(met(4 * HOUR + 21 * MIN + 7 * SEC)).toBe("04:21:07");
  });

  it("does not wrap hours into days", () => {
    expect(met(27 * HOUR + 14 * MIN + 2 * SEC)).toBe("27:14:02");
    expect(met(132 * HOUR + 9 * SEC)).toBe("132:00:09");
  });

  it("truncates rather than rounds", () => {
    expect(met(59 * MIN + 59_999)).toBe("00:59:59");
  });

  it("clamps a negative elapsed to zero", () => {
    expect(met(-5 * HOUR)).toBe("00:00:00");
  });
});

describe("parseInstant", () => {
  it("reads a zone-less backend timestamp as UTC", () => {
    expect(parseInstant("2026-09-19T13:57:41.480578")).toBe(
      Date.UTC(2026, 8, 19, 13, 57, 41, 480),
    );
  });

  it("leaves a timestamp that already carries a zone alone", () => {
    const utc = Date.UTC(2026, 8, 19, 13, 57, 41);
    for (const iso of [
      "2026-09-19T13:57:41Z",
      "2026-09-19T13:57:41z",
      "2026-09-19T09:57:41-04:00",
      "2026-09-19T09:57:41-0400",
      "2026-09-19T15:57:41+02:00",
    ])
      expect(parseInstant(iso)).toBe(utc);
  });

  it("reads a date-only string as local midnight", () => {
    expect(parseInstant("2026-09-19")).toBe(new Date(2026, 8, 19).getTime());
  });

  it("hands back NaN for junk", () => {
    expect(Number.isNaN(parseInstant("not a date"))).toBe(true);
    expect(Number.isNaN(parseInstant(""))).toBe(true);
  });
});
