import { parseInstant } from "~/lib/format";
import { eventDays } from "./days";
import type {
  Calendar,
  CalendarEvent,
  EventPatch,
  NewEvent,
  RecurrenceRule,
} from "./model";
import { toRrule } from "./recurrence";

/** The event editor's fields. Days are `YYYY-MM-DD` and times `HH:mm`, on the operator's
 *  clock. `endDay` is the last day of an all-day event, not the day after it. */
export interface EventForm {
  title: string;
  allDay: boolean;
  startDay: string;
  startTime: string;
  endDay: string;
  endTime: string;
  location: string;
  recurrence: RecurrenceRule;
  calendarId: string;
}

const HOUR_MS = 3_600_000;
const DAY_MS = 24 * HOUR_MS;
const MIDNIGHT = "00:00";
const DEFAULT_START = "09:00";
const LAST_HOUR = 23;

const pad = (n: number, width = 2): string => String(n).padStart(width, "0");

const dayField = (d: Date): string =>
  `${pad(d.getFullYear(), 4)}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;

const timeField = (d: Date): string =>
  `${pad(d.getHours())}:${pad(d.getMinutes())}`;

/** A wall-clock reading as a number, for arithmetic no clock change can bend. */
const wall = (day: string, time: string): number =>
  Date.parse(`${day}T${time}Z`);

function wallFields(at: number): { day: string; time: string } {
  const iso = new Date(at).toISOString();
  return { day: iso.slice(0, 10), time: iso.slice(11, 16) };
}

/** An empty form for `day`: the next hour when that is today, else the morning. */
export function newEventForm(
  day: Date,
  now: Date,
  calendarId: string,
): EventForm {
  const startDay = dayField(day);
  const startTime =
    startDay === dayField(now)
      ? `${pad(Math.min(now.getHours() + 1, LAST_HOUR))}:00`
      : DEFAULT_START;
  const end = wallFields(wall(startDay, startTime) + HOUR_MS);
  return {
    title: "",
    allDay: false,
    startDay,
    startTime,
    endDay: end.day,
    endTime: end.time,
    location: "",
    recurrence: "none",
    calendarId,
  };
}

/** The form that shows a stored event. */
export function formFromEvent(evt: CalendarEvent): EventForm {
  const days = evt.allDay ? eventDays(evt) : null;
  const start = days?.first ?? new Date(parseInstant(evt.start));
  const end = days?.last ?? new Date(parseInstant(evt.end));
  return {
    title: evt.title,
    allDay: evt.allDay,
    startDay: dayField(start),
    startTime: days ? DEFAULT_START : timeField(start),
    endDay: dayField(end),
    endTime: days
      ? wallFields(wall(dayField(end), DEFAULT_START) + HOUR_MS).time
      : timeField(end),
    location: evt.location ?? "",
    recurrence: evt.recurrence,
    calendarId: evt.calendarId,
  };
}

/** Changes the start and moves the end with it, so the event keeps its length. An all-day
 *  event moves by its days alone; its hidden times stay as they are. */
export function moveStart(
  form: EventForm,
  change: Partial<Pick<EventForm, "startDay" | "startTime">>,
): EventForm {
  const next = { ...form, ...change };
  const at = (day: string, time: string) =>
    wall(day, form.allDay ? MIDNIGHT : time);
  const to = at(next.startDay, next.startTime);
  // A date being typed is blank for a moment; the end waits until it reads again.
  if (Number.isNaN(to)) return next;
  const length =
    at(form.endDay, form.endTime) - at(form.startDay, form.startTime);
  const end = at(next.endDay, next.endTime);
  let moved = end;
  if (length >= 0) moved = to + length;
  else if (!(end >= to)) moved = to + (form.allDay ? 0 : HOUR_MS);
  const { day, time } = wallFields(moved);
  return { ...next, endDay: day, endTime: form.allDay ? next.endTime : time };
}

/** Turns "All day" on or off. An event that ends at midnight doesn't reach into the day that
 *  begins then, so that day isn't its last one. */
export function setAllDay(form: EventForm, allDay: boolean): EventForm {
  const next = { ...form, allDay };
  const midnight = wall(form.endDay, form.endTime);
  if (allDay === form.allDay || form.endTime !== MIDNIGHT) return next;
  if (Number.isNaN(midnight)) return next;
  if (!allDay) return { ...next, endDay: wallFields(midnight + DAY_MS).day };
  const lastDay = wallFields(midnight - DAY_MS).day;
  return { ...next, endDay: lastDay < form.startDay ? form.endDay : lastDay };
}

const instant = (day: string, time: string): number =>
  Date.parse(`${day}T${time}`);

/** Why the form can't be saved, or `null` when it can. */
export function formProblem(form: EventForm): string | null {
  if (!form.title.trim()) return "Give the event a title";
  if (!form.calendarId) return "Choose a calendar";
  const time = (value: string) => (form.allDay ? MIDNIGHT : value);
  const start = instant(form.startDay, time(form.startTime));
  const end = instant(form.endDay, time(form.endTime));
  if (Number.isNaN(start)) return "Set when the event starts";
  if (Number.isNaN(end)) return "Set when the event ends";
  if (end < start) return "The event ends before it starts";
  return null;
}

/** All-day dates travel as UTC midnights whatever the operator's zone. */
const wireDay = (day: string, plus = 0): string => {
  const at = new Date(wall(day, MIDNIGHT));
  at.setUTCDate(at.getUTCDate() + plus);
  return at.toISOString();
};

const wireStart = (form: EventForm): string =>
  form.allDay
    ? wireDay(form.startDay)
    : new Date(instant(form.startDay, form.startTime)).toISOString();

/** The end the backend stores: for an all-day event, the day after its last. */
const wireEnd = (form: EventForm): string =>
  form.allDay
    ? wireDay(form.endDay, 1)
    : new Date(instant(form.endDay, form.endTime)).toISOString();

export function toNewEvent(form: EventForm, timezone: string): NewEvent {
  return {
    calendarId: form.calendarId,
    title: form.title.trim(),
    start: wireStart(form),
    end: wireEnd(form),
    allDay: form.allDay,
    timezone,
    location: form.location.trim() || undefined,
    rrule: toRrule(form.recurrence),
  };
}

const startKey = (form: EventForm): string =>
  form.allDay ? form.startDay : `${form.startDay}T${form.startTime}`;

const endKey = (form: EventForm): string =>
  form.allDay ? form.endDay : `${form.endDay}T${form.endTime}`;

/**
 * Only what differs between two forms, so saving a new title can't move the event, flatten
 * its repeat rule or change the zone it repeats in.
 *
 * @param from The form as it opened. It must be valid.
 * @param to The form as edited. It must be valid.
 * @param timezone The operator's zone, sent only when the edit gives a time a new meaning:
 *   an all-day event gets a time, or a single event starts to repeat.
 */
export function toPatch(
  from: EventForm,
  to: EventForm,
  timezone: string,
): EventPatch {
  const patch: EventPatch = {};
  const switched = from.allDay !== to.allDay;
  if (to.title.trim() !== from.title.trim()) patch.title = to.title.trim();
  if (to.location.trim() !== from.location.trim())
    patch.location = to.location.trim();
  if (to.calendarId !== from.calendarId) patch.calendarId = to.calendarId;
  if (switched) patch.allDay = to.allDay;
  const starts = switched || startKey(to) !== startKey(from);
  if (starts) patch.start = wireStart(to);
  // A single date sent a start without an end keeps its length, not its end.
  if (starts || endKey(to) !== endKey(from)) patch.end = wireEnd(to);
  if (to.recurrence !== from.recurrence) {
    if (to.recurrence === "none") patch.clearRrule = true;
    else patch.rrule = toRrule(to.recurrence);
  }
  const repeats = from.recurrence === "none" && to.recurrence !== "none";
  if (!to.allDay && (switched || repeats)) patch.timezone = timezone;
  return patch;
}

/** Whether the form holds anything the opened one didn't. */
export function formChanged(from: EventForm, to: EventForm): boolean {
  return (
    from.title.trim() !== to.title.trim() ||
    from.location.trim() !== to.location.trim() ||
    from.calendarId !== to.calendarId ||
    from.allDay !== to.allDay ||
    from.recurrence !== to.recurrence ||
    startKey(from) !== startKey(to) ||
    endKey(from) !== endKey(to)
  );
}

/** The calendars an event can be written to. A sync overwrites edits to a read-only one. */
export const writableCalendars = (calendars: Calendar[]): Calendar[] =>
  calendars.filter((c) => !c.readOnly);
