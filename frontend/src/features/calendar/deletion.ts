import type { Calendar, CalendarEvent, StoredEvent } from "./model";
import { oneOrAll } from "./series";
import { GUESTS_TOLD } from "./serverNote";

/**
 * What the delete dialog says before anything goes.
 *
 * @param evt The event or occurrence the operator opened.
 * @param series The stored event behind an occurrence.
 * @param calendar The calendar it is on, whose server may hold a copy.
 */
export function deletionDetail(
  evt: CalendarEvent,
  series: StoredEvent | undefined,
  calendar: Calendar | undefined,
): string {
  const server = calendar?.synced === true;
  if (!series)
    return `${server ? `It is deleted from the calendar's server too. ${GUESTS_TOLD} ` : ""}This can't be undone.`;
  const copy = server
    ? ` Whichever you choose is deleted from the calendar's server too. ${GUESTS_TOLD}`
    : "";
  return `${oneOrAll("Delete", evt, series)}${copy} This can't be undone.`;
}
