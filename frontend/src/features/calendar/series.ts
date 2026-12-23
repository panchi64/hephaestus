import { clockTime, parseInstant, plural, shortDate } from "~/lib/format";
import { eventDays } from "./days";
import type { CalendarEvent, LostDate, Occurrence, StoredEvent } from "./model";
import { recurrenceLabel } from "./recurrence";

/* How the page speaks of one date of a series and of the whole. */

/** The day an event or date begins on. */
export const dayOf = ({
  start,
  allDay,
}: Pick<CalendarEvent, "start" | "allDay">): string => {
  const days = eventDays({ start, allDay, end: start });
  return days ? shortDate(days.first) : "an unknown date";
};

/** Whether a repeating event has no rule here: an invitation to only some of its dates. */
const onlySomeDates = (evt: CalendarEvent): boolean =>
  evt.recurring && evt.recurrence === "none";

/** How an event repeats, for its detail. */
export const repeatsLabel = (evt: CalendarEvent): string =>
  onlySomeDates(evt)
    ? "Some dates of a series"
    : recurrenceLabel(evt.recurrence);

/** Whether to say that a date was changed on its own. A date without its series always counts
 *  as changed, so there it would say nothing. */
export const changedAlone = (date: Occurrence): boolean =>
  date.changed && date.recurrence !== "none";

/**
 * Asks about one date of a series or the whole of it.
 *
 * @param verb What the operator is about to do, as the question's first word.
 * @param date The occurrence the operator opened.
 * @param series The stored event behind it; its date is the first one's.
 */
export function oneOrAll(
  verb: "Edit" | "Delete",
  date: CalendarEvent,
  series: StoredEvent,
): string {
  const all = onlySomeDates(series)
    ? `all ${series.changedDates} dates of its series that are here`
    : `the whole series that began on ${dayOf(series)}`;
  return `${verb} only the occurrence on ${dayOf(date)}, or ${all}?`;
}

/** What the editor says while it changes one date. */
export const occurrenceNote = (date: CalendarEvent): string =>
  `This changes only the occurrence on ${dayOf(date)}. The rest of the series stays as it is.`;

/** What the editor says while it changes a whole series. */
export function seriesNote(series: StoredEvent): string {
  const note =
    "This changes every event in the series. The dates below are the first one's.";
  const own = series.changedDates;
  if (own === 0 || onlySomeDates(series)) return note;
  return `${note} ${plural(own, "date")} changed on ${own === 1 ? "its own keeps its" : "their own keep their"} changes.`;
}

/** Each date by the day it shows on, in that order, with its time where another shows on that
 *  day too. */
function namesOf(dates: LostDate[]): string[] {
  const shown = [...dates].sort(
    (a, b) => parseInstant(a.start) - parseInstant(b.start),
  );
  const days = shown.map(dayOf);
  return shown.map(({ start, allDay }, i) => {
    const alone = days.indexOf(days[i]) === days.lastIndexOf(days[i]);
    return alone || allDay ? days[i] : `${days[i]} at ${clockTime(start)}`;
  });
}

/** What saving a series costs when its new schedule has no place for these dates. */
export function lostDatesDetail(dates: LostDate[]): string {
  const names = namesOf(dates);
  if (names.length === 1)
    return `The new schedule has no place for ${names[0]}, which was changed on its own. Saving deletes that date. This can't be undone.`;
  return `The new schedule has no place for ${names.slice(0, -1).join(", ")} and ${names.at(-1)}, which were changed on their own. Saving deletes those dates. This can't be undone.`;
}
