import { shortDate } from "~/lib/format";
import { eventDays } from "./days";
import type { Calendar, CalendarEvent } from "./model";

const dayOf = (evt: CalendarEvent): string => {
  const days = eventDays(evt);
  return days ? shortDate(days.first) : "an unknown date";
};

const GUESTS_TOLD = "If other people are invited, the server may tell them.";

/**
 * What the delete dialog says before anything goes.
 *
 * @param evt The event or occurrence the operator opened.
 * @param series The stored event behind an occurrence; its date is the first one's.
 * @param calendar The calendar it is on, whose server may hold a copy.
 */
export function deletionDetail(
  evt: CalendarEvent,
  series: CalendarEvent | undefined,
  calendar: Calendar | undefined,
): string {
  const server = calendar?.synced === true;
  if (!series)
    return `${server ? `It is deleted from the calendar's server too. ${GUESTS_TOLD} ` : ""}This can't be undone.`;
  const copy = server
    ? ` Whichever you choose is deleted from the calendar's server too. ${GUESTS_TOLD}`
    : "";
  return `Delete only the occurrence on ${dayOf(evt)}, or the whole series that began on ${dayOf(series)}?${copy} This can't be undone.`;
}
