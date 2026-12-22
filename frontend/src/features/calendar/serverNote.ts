import type { Calendar } from "./model";

export const GUESTS_TOLD =
  "If other people are invited, the server may tell them.";

/**
 * What the editor says about the copy on a calendar's server before an event is saved.
 *
 * @param from The calendar a stored event is on; none for a new event.
 * @param to The calendar chosen in the form.
 * @returns The note, or `null` when no server holds the event.
 */
export function saveNote(
  from: Calendar | undefined,
  to: Calendar | undefined,
): string | null {
  if (!from?.synced) return null;
  if (to && !to.synced)
    return "Saving deletes the event from the calendar's server, with its reminders and anything else only the server keeps.";
  return `Saving changes the copy on the calendar's server too. ${GUESTS_TOLD}`;
}
