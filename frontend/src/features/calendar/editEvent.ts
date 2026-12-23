import { choose, confirm } from "~/ui";
import {
  browserZone,
  createEvent,
  fetchStoredEvent,
  lostDatesOf,
  updateEvent,
  updateOccurrence,
} from "./data";
import {
  formFromEvent,
  toNewEvent,
  toPatch,
  type EventForm,
} from "./eventForm";
import type {
  CalendarEvent,
  EventPatch,
  Occurrence,
  StoredEvent,
} from "./model";
import { lostDatesDetail, oneOrAll } from "./series";

/** What a save changes: an event of its own, a whole series, or one date of it. */
export type EditTarget =
  | { kind: "event"; event: CalendarEvent }
  | { kind: "series"; event: StoredEvent }
  | { kind: "occurrence"; event: Occurrence };

/** What the editor opens on. Without a `target` it creates an event. */
export interface EditorSeed {
  form: EventForm;
  target?: EditTarget;
}

const seedFor = (target: EditTarget): EditorSeed => ({
  form: formFromEvent(target.event),
  target,
});

/**
 * What the editor opens on for an event, asking first whether a repeating one changes on this
 * date or as a whole.
 *
 * @param load Runs the read of the series, never held while the question is open.
 * @param open Whether the event is still the one on screen.
 * @param during Whether the question may stay on screen. Reactive.
 * @returns The seed, or `null` when the operator changed their mind.
 */
export async function chooseEdit(
  evt: Occurrence,
  load: (read: () => Promise<StoredEvent>) => Promise<StoredEvent | undefined>,
  open: () => boolean,
  during: () => boolean,
): Promise<EditorSeed | null> {
  if (!evt.recurring) return seedFor({ kind: "event", event: evt });
  const series = await load(() => fetchStoredEvent(evt.eventId));
  if (!series || !open()) return null;
  const choice = await choose({
    title: `Edit "${evt.title}"?`,
    detail: oneOrAll("Edit", evt, series),
    during,
    confirmLabel: "Edit occurrence",
    alternateLabel: "Edit series",
  });
  if (choice === "cancel") return null;
  return seedFor(
    choice === "confirm"
      ? { kind: "occurrence", event: evt }
      : { kind: "series", event: series },
  );
}

/** Saves a series, asking first when that deletes dates changed on their own, and again when
 *  the dates it would delete are no longer only the ones agreed to. */
async function saveSeries(
  series: StoredEvent,
  patch: EventPatch,
  here: () => boolean,
  during: () => boolean,
): Promise<boolean> {
  try {
    await updateEvent(series.eventId, patch);
    return true;
  } catch (err) {
    const lost = lostDatesOf(err);
    if (!lost || !here()) throw err;
    const agreed = await confirm({
      title: `Save "${series.title}" and delete changed dates?`,
      detail: lostDatesDetail(lost),
      during,
      tone: "alert",
      confirmLabel: "Save and delete",
      cancelLabel: "Keep editing",
    });
    if (!agreed) return false;
    const dropChangedDates = lost.map((date) => date.originalStart);
    return saveSeries(series, { ...patch, dropChangedDates }, here, during);
  }
}

/**
 * Saves an edited form to what it was opened on.
 *
 * @param here Whether that form is still open.
 * @param during Whether a question may stay on screen. Reactive.
 * @returns Whether it was saved; `false` when the operator went back to the form.
 */
export async function saveForm(
  seed: EditorSeed,
  next: EventForm,
  here: () => boolean,
  during: () => boolean,
): Promise<boolean> {
  const { target, form } = seed;
  if (!target) {
    await createEvent(toNewEvent(next, browserZone()));
    return true;
  }
  const patch = toPatch(form, next, browserZone());
  if (target.kind === "series")
    return saveSeries(target.event, patch, here, during);
  if (target.kind === "occurrence") await updateOccurrence(target.event, patch);
  else await updateEvent(target.event.eventId, patch);
  return true;
}
