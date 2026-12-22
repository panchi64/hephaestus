import { calendarDay, clockTime, localDay, parseInstant } from "~/lib/format";
import type { CalendarEvent } from "./model";

/* Which day an event is on. A day is a `Date` at local midnight, compared by `getTime()`.
   Days are stepped by calendar fields, because a day is 23 or 25 hours at a clock change. */

/** The part of an event that says when it is. */
export type EventTimes = Pick<CalendarEvent, "start" | "end" | "allDay">;

const addDays = (day: Date, n: number): Date =>
  new Date(day.getFullYear(), day.getMonth(), day.getDate() + n);

export const monthOf = (at: Date): Date =>
  new Date(at.getFullYear(), at.getMonth(), 1);

export const addMonths = (month: Date, n: number): Date =>
  new Date(month.getFullYear(), month.getMonth() + n, 1);

/** The month's days in whole weeks from Monday, padded from the months either side. */
export function monthGrid(month: Date): Date[] {
  const padding = (month.getDay() + 6) % 7;
  const lastDate = addDays(addMonths(month, 1), -1).getDate();
  const cells = Math.ceil((padding + lastDate) / 7) * 7;
  return Array.from({ length: cells }, (_, i) => addDays(month, i - padding));
}

/** The instants to load for a month: a month either side, which covers the grid's padding
 *  and the all-day events whose UTC dates sit outside the local month. */
export function monthWindow(month: Date): { start: string; end: string } {
  return {
    start: addMonths(month, -1).toISOString(),
    end: addMonths(month, 2).toISOString(),
  };
}

/** The first and last day an event covers, or `null` when its times don't parse. An
 *  all-day event's stored end is the day after its last. */
export function eventDays(evt: EventTimes): { first: Date; last: Date } | null {
  if (evt.allDay) {
    const first = calendarDay(evt.start);
    const end = calendarDay(evt.end);
    if (!first) return null;
    return { first, last: end && end > first ? addDays(end, -1) : first };
  }
  const first = localDay(evt.start);
  if (!first) return null;
  // An event that ends at midnight isn't on the day that begins then.
  const last = localDay(new Date(parseInstant(evt.end) - 1));
  return { first, last: last && last > first ? last : first };
}

/** When an event begins, in epoch ms: local midnight for an all-day one. */
function beginsAt(evt: EventTimes): number {
  return evt.allDay
    ? (calendarDay(evt.start)?.getTime() ?? NaN)
    : parseInstant(evt.start);
}

/** The first moment an event is over, in epoch ms. */
function overAt(evt: EventTimes): number {
  if (!evt.allDay) return parseInstant(evt.end);
  const days = eventDays(evt);
  return days ? addDays(days.last, 1).getTime() : NaN;
}

const byStart = (a: CalendarEvent, b: CalendarEvent): number =>
  beginsAt(a) - beginsAt(b) || Number(b.allDay) - Number(a.allDay);

/** The events on each of `days`, keyed by `getTime()` and in order of start. */
export function eventsByDay(
  events: CalendarEvent[],
  days: Date[],
): Map<number, CalendarEvent[]> {
  const placed = new Map<number, CalendarEvent[]>(
    days.map((day) => [day.getTime(), []]),
  );
  for (const evt of [...events].sort(byStart)) {
    const span = eventDays(evt);
    if (!span) continue;
    for (const day of days)
      if (day >= span.first && day <= span.last)
        placed.get(day.getTime())?.push(evt);
  }
  return placed;
}

/** The events with at least one day in the month. */
export function eventsInMonth(
  events: CalendarEvent[],
  month: Date,
): CalendarEvent[] {
  const next = addMonths(month, 1);
  return events.filter((evt) => {
    const span = eventDays(evt);
    return span !== null && span.first < next && span.last >= month;
  });
}

/** The next events, one still under way included. */
export function upcomingEvents(
  events: CalendarEvent[],
  now: number,
  limit: number,
): CalendarEvent[] {
  return events
    .filter((evt) => overAt(evt) > now || beginsAt(evt) >= now)
    .sort(byStart)
    .slice(0, limit);
}

/** The start time to print on `day`; `null` when the event lasts all day or began on an
 *  earlier one. */
export function startTimeOn(evt: EventTimes, day: Date): string | null {
  if (evt.allDay || localDay(evt.start)?.getTime() !== day.getTime())
    return null;
  return clockTime(evt.start);
}
