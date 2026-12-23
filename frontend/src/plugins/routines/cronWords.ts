/** A five-field cron expression in words. It answers `null` for anything it can't put
 *  exactly, so the caller shows the expression rather than a wrong sentence. */
import { clockTime, monthHeading, ordinal } from "~/lib/format";

const WEEKDAYS = [
  "Sundays",
  "Mondays",
  "Tuesdays",
  "Wednesdays",
  "Thursdays",
  "Fridays",
  "Saturdays",
];
const LONGEST_DAY_IN = [31, 29, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31];
const PART = /^(\*|(\d+)(?:-(\d+))?)(?:\/(\d+))?$/;

/** The values a field selects, ascending. `null` for names, `?`, `L`, `#`, wrapped ranges,
 *  a step on a single number, and `n-n`, which croniter reads as the whole field. */
function parseField(
  field: string,
  min: number,
  max: number,
  starMax = max,
): number[] | null {
  const values = new Set<number>();
  for (const part of field.split(",")) {
    const match = PART.exec(part);
    if (!match) return null;
    const [, base, from, to, stepText] = match;
    if (stepText !== undefined && base !== "*" && to === undefined) return null;
    if (to !== undefined && Number(from) === Number(to)) return null;
    const start = base === "*" ? min : Number(from);
    const end = base === "*" ? starMax : Number(to ?? from);
    const step = Number(stepText ?? 1);
    if (start < min || end > max || start > end || step < 1) return null;
    for (let v = start; v <= end; v += step) values.add(v);
  }
  return [...values].sort((a, b) => a - b);
}

function joined(items: string[]): string {
  if (items.length < 2) return items.join("");
  return `${items.slice(0, -1).join(", ")} and ${items.at(-1)}`;
}

const contiguous = (values: number[]): boolean =>
  values.every((v, i) => i === 0 || v === values[i - 1]! + 1);

/** The step of a list that repeats evenly all the way round `total`, else `null`. */
function evenStep(values: number[], total: number): number | null {
  const step = values[1];
  if (step === undefined || total % step !== 0) return null;
  if (values.length !== total / step) return null;
  return values.every((v, i) => v === i * step) ? step : null;
}

const at = (hour: number, minute: number): string =>
  clockTime(new Date(2000, 0, 1, hour, minute));

const minutesPast = (m: number): string =>
  `at ${m} ${m === 1 ? "minute" : "minutes"} past`;

type Time =
  /** Named clock times, led by the days they fall on. */
  | { times: string }
  /** A repeating span, followed by the days it applies to. */
  | { every: string };

function timeWords(minuteField: string, hourField: string): Time | null {
  const minutes = parseField(minuteField, 0, 59);
  const hours = parseField(hourField, 0, 23);
  if (!minutes || !hours) return null;
  const first = minutes[0]!;
  const step = evenStep(minutes, 60);
  if (hours.length === 24) {
    if (minutes.length === 60) return { every: "Every minute" };
    if (minutes.length === 1) {
      return {
        every: first ? `Every hour ${minutesPast(first)}` : "Every hour",
      };
    }
    return step ? { every: `Every ${step} minutes` } : null;
  }
  if (minutes.length === 1 && hourField.startsWith("*/")) {
    const apart = evenStep(hours, 24);
    if (apart) {
      const past = first ? ` ${minutesPast(first)}` : "";
      return { every: `Every ${apart} hours${past}` };
    }
  }
  if (minutes.length * hours.length <= 4) {
    return {
      times: joined(hours.flatMap((h) => minutes.map((m) => at(h, m)))),
    };
  }
  if (!contiguous(hours)) return null;
  const span = `from ${at(hours[0]!, first)} to ${at(hours.at(-1)!, minutes.at(-1)!)}`;
  if (minutes.length === 1) return { every: `Every hour ${span}` };
  if (minutes.length === 60) return { every: `Every minute ${span}` };
  return step ? { every: `Every ${step} minutes ${span}` } : null;
}

/** `lead` opens a sentence that names a time; `tail` follows a repeating span. */
interface Days {
  lead: string;
  tail: string;
}

const EVERY_DAY: Days = { lead: "Every day", tail: "" };

function weekdayDays(days: number[]): Days {
  if (days.length === 7) return EVERY_DAY;
  const key = days.join();
  if (key === "1,2,3,4,5") return { lead: "Weekdays", tail: "on weekdays" };
  if (key === "0,6") return { lead: "Weekends", tail: "on weekends" };
  // The week reads Monday first.
  const names = [...days]
    .sort((a, b) => (a || 7) - (b || 7))
    .map((d) => WEEKDAYS[d]!);
  return { lead: joined(names), tail: `on ${joined(names)}` };
}

function monthDays(days: number[]): Days | null {
  if (days.length === 31) return EVERY_DAY;
  const range = days.length > 2 && contiguous(days);
  if (!range && days.length > 5) return null;
  const list = range
    ? `${ordinal(days[0]!)} to ${ordinal(days.at(-1)!)}`
    : joined(days.map(ordinal));
  const phrase = `on the ${list} of the month`;
  return { lead: `O${phrase.slice(1)}`, tail: phrase };
}

function dayWords(dom: string, month: string, dow: string): Days | null {
  const dates = parseField(dom, 1, 31);
  const week = parseField(dow, 0, 7, 6);
  if (!dates || !week) return null;
  const weekdays = [...new Set(week.map((d) => d % 7))].sort((a, b) => a - b);
  if (dow === "*") {
    if (dom === "*") return EVERY_DAY;
    const months = parseField(month, 1, 12);
    const fires = months?.some((m) => dates[0]! <= LONGEST_DAY_IN[m - 1]!);
    return fires ? monthDays(dates) : null;
  }
  if (dom === "*") return weekdayDays(weekdays);
  // Cron fires on either field once both are restricted; a `*` step there varies by reader.
  if (dom.startsWith("*") || dow.startsWith("*")) return null;
  if (dates.length === 31 || weekdays.length === 7) return EVERY_DAY;
  const byDate = monthDays(dates);
  if (!byDate) return null;
  const byWeek = weekdayDays(weekdays);
  return {
    lead: `${byDate.lead} and ${byWeek.tail}`,
    tail: `${byDate.tail} and ${byWeek.tail}`,
  };
}

/** The months clause, empty when the schedule runs all year. */
function monthWords(field: string): string | null {
  const months = parseField(field, 1, 12);
  if (!months) return null;
  if (months.length === 12) return "";
  const name = (m: number) =>
    monthHeading(new Date(2000, m - 1, 1), new Date(2000, 0, 1));
  if (months.length > 2 && contiguous(months)) {
    return `, from ${name(months[0]!)} to ${name(months.at(-1)!)}`;
  }
  return `, in ${joined(months.map(name))}`;
}

export function cronWords(cron: string): string | null {
  const fields = cron.trim().split(/\s+/);
  if (fields.length !== 5) return null;
  const [minute, hour, dom, month, dow] = fields as [
    string,
    string,
    string,
    string,
    string,
  ];
  const time = timeWords(minute, hour);
  const days = dayWords(dom, month, dow);
  const months = monthWords(month);
  if (!time || !days || months === null) return null;
  if ("times" in time) return `${days.lead} at ${time.times}${months}`;
  return `${time.every}${days.tail ? ` ${days.tail}` : ""}${months}`;
}
