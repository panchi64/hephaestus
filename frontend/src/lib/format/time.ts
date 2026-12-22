// Instants and durations. Everything the operator reads is local time on a 12-hour clock.

const ZONED = /([Zz]|[+-]\d{2}:?\d{2})$/;
const DATE_ONLY = /^\d{4}-\d{2}-\d{2}$/;
const MINUTE_MS = 60_000;

export type Instant = string | Date;

/** An ISO-8601 instant from the backend as epoch milliseconds, `NaN` if unparseable. A
 *  date-only string is local midnight of that day. */
export function parseInstant(iso: string): number {
  if (!iso) return NaN;
  // `Date.parse` alone reads a date-only string as UTC, the day before west of Greenwich.
  if (DATE_ONLY.test(iso)) return Date.parse(`${iso}T00:00:00`);
  // The backend stores UTC but can omit the `Z`, which `Date.parse` reads as local time.
  const needsZone = iso.includes("T") && !ZONED.test(iso);
  return Date.parse(needsZone ? `${iso}Z` : iso);
}

function toDate(at: Instant): Date | null {
  const d = new Date(at instanceof Date ? at.getTime() : parseInstant(at));
  return Number.isNaN(d.getTime()) ? null : d;
}

/** What an unreadable instant prints as. */
const raw = (at: Instant): string => (typeof at === "string" ? at : "");

const two = (n: number): string => n.toString().padStart(2, "0");

/** Local midnight of the day an instant falls on, comparable by `getTime()`. */
export function localDay(at: Instant): Date | null {
  const d = toDate(at);
  return d && new Date(d.getFullYear(), d.getMonth(), d.getDate());
}

/** Local midnight of the day named by a UTC-midnight instant, such as an all-day event's
 *  start or exclusive end, so the day doesn't shift with the zone. */
export function calendarDay(iso: string): Date | null {
  const d = toDate(iso);
  if (!d || DATE_ONLY.test(iso)) return d;
  return new Date(d.getUTCFullYear(), d.getUTCMonth(), d.getUTCDate());
}

/** A fixed-width, always three-field elapsed clock (`04:21:07`, `132:00:09`). Hours never
 *  wrap into days, and a negative input reads as zero. */
export function met(ms: number): string {
  const total = Math.max(0, Math.floor(ms / 1000));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  return `${two(hours)}:${two(minutes)}:${two(total % 60)}`;
}

/** A duration at its coarsest useful unit, two at most, rounded down (`840ms`, `20.5s`,
 *  `39m44s`, `2h13m`). */
export function duration(ms: number): string {
  if (ms < 1000) return `${Math.floor(ms)}ms`;
  const totalSeconds = ms / 1000;
  if (totalSeconds < 60) return `${(Math.floor(ms / 100) / 10).toFixed(1)}s`;
  const minutes = Math.floor(totalSeconds / 60);
  if (minutes < 60) return `${minutes}m${Math.floor(totalSeconds % 60)}s`;
  return `${Math.floor(minutes / 60)}h${two(minutes % 60)}m`;
}

/**
 * A compact UTC readout (`2026-06-07 14:32:05Z`).
 *
 * @deprecated Use `dateTime`, which reads the operator's clock.
 */
export function timestamp(iso: string): string {
  const d = toDate(iso);
  if (!d) return iso;
  return (
    `${d.getUTCFullYear()}-${two(d.getUTCMonth() + 1)}-${two(d.getUTCDate())} ` +
    `${two(d.getUTCHours())}:${two(d.getUTCMinutes())}:${two(d.getUTCSeconds())}Z`
  );
}

/**
 * The UTC calendar date (`2026-06-07`).
 *
 * @deprecated Use `shortDate`, which reads the operator's calendar.
 */
export function date(iso: string): string {
  const d = toDate(iso);
  if (!d || DATE_ONLY.test(iso)) return iso;
  return `${d.getUTCFullYear()}-${two(d.getUTCMonth() + 1)}-${two(d.getUTCDate())}`;
}

// Spelled out because `Intl` writes `Sep` where the product writes `Sept`.
const MONTHS_SHORT = [
  "Jan",
  "Feb",
  "Mar",
  "Apr",
  "May",
  "June",
  "July",
  "Aug",
  "Sept",
  "Oct",
  "Nov",
  "Dec",
];

const MONTHS = [
  "January",
  "February",
  "March",
  "April",
  "May",
  "June",
  "July",
  "August",
  "September",
  "October",
  "November",
  "December",
];

const DAYS_SHORT = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];

/** A day of the month, `22nd`. */
export function ordinal(day: number): string {
  if (day >= 11 && day <= 13) return `${day}th`;
  return `${day}${["th", "st", "nd", "rd"][day % 10] ?? "th"}`;
}

/** `Thu, Sept 10th 2026`. */
function longDate(d: Date): string {
  return `${DAYS_SHORT[d.getDay()]}, ${MONTHS_SHORT[d.getMonth()]} ${ordinal(d.getDate())} ${d.getFullYear()}`;
}

function twelveHour(d: Date, seconds = false): string {
  const hours = d.getHours();
  const tail = seconds ? `:${two(d.getSeconds())}` : "";
  return `${hours % 12 || 12}:${two(d.getMinutes())}${tail} ${hours < 12 ? "AM" : "PM"}`;
}

/** The local time of day, `9:03 PM`. Unreadable input is returned as it is. */
export function clockTime(at: Instant): string {
  const d = toDate(at);
  return d ? twelveHour(d) : raw(at);
}

/** The local time of day with seconds, `9:03:05 PM`, for a readout that ticks. */
export function clockTimeSeconds(at: Instant): string {
  const d = toDate(at);
  return d ? twelveHour(d, true) : raw(at);
}

/** The local date and time for tables and details, `Dec 22 2026, 9:03 PM`. */
export function dateTime(at: Instant): string {
  const d = toDate(at);
  if (!d) return raw(at);
  return `${MONTHS_SHORT[d.getMonth()]} ${d.getDate()} ${d.getFullYear()}, ${twelveHour(d)}`;
}

/** The local date, `Dec 22`, with the year only when it differs from `now`'s. */
export function shortDate(at: Instant, now: Date = new Date()): string {
  const d = toDate(at);
  if (!d) return raw(at);
  const day = `${MONTHS_SHORT[d.getMonth()]} ${d.getDate()}`;
  return d.getFullYear() === now.getFullYear()
    ? day
    : `${day} ${d.getFullYear()}`;
}

/** The local date by its weekday, `Tue, Dec 22`, for a date read as "today". */
export function weekdayDate(at: Instant): string {
  const d = toDate(at);
  return d ? `${DAYS_SHORT[d.getDay()]}, ${shortDate(d, d)}` : raw(at);
}

/** A month as a heading, `March`, with the year only when it differs from `now`'s. */
export function monthHeading(at: Date, now: Date): string {
  const month = MONTHS[at.getMonth()];
  return at.getFullYear() === now.getFullYear()
    ? month
    : `${month} ${at.getFullYear()}`;
}

/** The local calendar day an instant falls on, as an equality key; `null` when it does
 *  not parse. */
export function localDayKey(iso: string): string | null {
  const d = toDate(iso);
  if (!d) return null;
  return `${d.getFullYear()}-${d.getMonth()}-${d.getDate()}`;
}

/** The day an instant falls on, as a heading: `Today`, `Yesterday`, else written out. */
export function dayLabel(iso: string, now: number): string {
  const d = toDate(iso);
  if (!d) return iso;
  const today = new Date(now);
  // Built from calendar fields, not by subtracting 24h, so a DST day is still one day.
  const daysBack = (n: number) =>
    new Date(today.getFullYear(), today.getMonth(), today.getDate() - n);
  const same = (a: Date, b: Date) =>
    a.getFullYear() === b.getFullYear() &&
    a.getMonth() === b.getMonth() &&
    a.getDate() === b.getDate();
  if (same(d, daysBack(0))) return "Today";
  if (same(d, daysBack(1))) return "Yesterday";
  return longDate(d);
}

/** A turn's local stamp, written out: `Thu, Sept 10th 2026 @ 9:03 PM`. */
export function longTimestamp(at: Instant): string {
  const d = toDate(at);
  return d ? `${longDate(d)} @ ${twelveHour(d)}` : raw(at);
}

/** `2m`, `4h`, `16d`, rounded down; `null` under a minute. */
function span(ms: number): string | null {
  const minutes = Math.floor(ms / MINUTE_MS);
  if (minutes < 1) return null;
  if (minutes < 60) return `${minutes}m`;
  const hours = Math.floor(minutes / 60);
  return hours < 24 ? `${hours}h` : `${Math.floor(hours / 24)}d`;
}

/** An age as `now`, `2m`, `4h` or `16d`, rounded down; `undefined` if unparseable. */
export function compactAge(
  at: Instant,
  now: Date = new Date(),
): string | undefined {
  const d = toDate(at);
  if (!d) return undefined;
  return span(now.getTime() - d.getTime()) ?? "now";
}

/** Coarse relative time for uppercase labels (`3M AGO`, `IN 5D`), rounded down. */
export function relativeTime(iso: string, now: Date = new Date()): string {
  const then = parseInstant(iso);
  if (Number.isNaN(then)) return iso;
  const delta = now.getTime() - then;
  const size = span(Math.abs(delta))?.toUpperCase();
  if (!size) return "NOW";
  return delta < 0 ? `IN ${size}` : `${size} AGO`;
}
