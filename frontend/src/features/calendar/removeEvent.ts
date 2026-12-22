import { choose, errorText, toast } from "~/ui";
import type { InFlight } from "~/lib/inFlight";
import { deleteEvent, deleteOccurrence, fetchStoredEvent } from "./data";
import { deletionDetail } from "./deletion";
import type { Calendar, CalendarEvent, Occurrence } from "./model";

/** The in-flight key of one event's deletion. */
export const deletionOf = (evt: CalendarEvent): `delete:${string}` =>
  `delete:${evt.eventId}`;

/**
 * Asks, then deletes the event, or for a series the occurrence or the whole of it.
 *
 * @param busy Holds `deletionOf(evt)` while a request is out, never while the question is.
 * @param during Whether the question may stay on screen. Reactive.
 * @returns Whether it was deleted.
 */
export async function removeEvent(
  evt: Occurrence,
  calendar: Calendar | undefined,
  busy: Pick<InFlight<`delete:${string}`>, "run">,
  during: () => boolean,
): Promise<boolean> {
  const key = deletionOf(evt);
  try {
    const series = evt.recurring
      ? await busy.run(key, () => fetchStoredEvent(evt.eventId))
      : undefined;
    if (evt.recurring && !series) return false;
    const choice = await choose({
      title: `Delete "${evt.title}"?`,
      detail: deletionDetail(evt, series, calendar),
      during,
      tone: "alert",
      confirmLabel: series ? "Delete series" : "Delete",
      alternateLabel: series ? "Delete occurrence" : "",
    });
    if (choice === "cancel") return false;
    const one = choice === "alternate";
    const deleted = await busy.run(key, async () => {
      await (one ? deleteOccurrence(evt) : deleteEvent(evt.eventId));
      return true;
    });
    if (!deleted) return false;
    const what = series ? "Series" : "Event";
    toast.success(`${one ? "Occurrence" : what} deleted`);
    return true;
  } catch (err) {
    toast.error(`Couldn't delete the event: ${errorText(err)}`);
    return false;
  }
}
