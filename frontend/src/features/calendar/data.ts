import { query, revalidate } from "@solidjs/router";
import { createMemo, type Accessor } from "solid-js";
import { api, isApiError } from "~/lib/api";
import type {
  Calendar,
  CalendarEvent,
  EventPatch,
  LostDate,
  NewEvent,
  Occurrence,
  OccurrencePatch,
  StoredEvent,
  SyncFailure,
} from "./model";
import { toRecurrence } from "./recurrence";

/* ── Backend DTOs → seam types ────────────────────────────────────────────── */

interface CalendarOut {
  id: string;
  name: string;
  tone: Calendar["tone"];
  synced: boolean;
  syncUrl: string | null;
  readOnly: boolean;
  lastSyncedAt: string | null;
}

interface EventFields {
  calendarId: string;
  title: string;
  start: string;
  end: string;
  timezone: string;
  allDay: boolean;
  description: string | null;
  location: string | null;
  rrule: string | null;
}

/** A stored event. For a series, `start` and `end` are its first occurrence's. */
interface EventOut extends EventFields {
  id: string;
  changedDates: string[];
}

interface OccurrenceOut extends EventFields {
  occurrenceId: string;
  eventId: string;
  recurring: boolean;
  originalStart: string;
  changed: boolean;
}

type DraftOut = Omit<EventFields, "calendarId">;

/** What one sync did across every linked calendar. */
export interface SyncAllOut {
  calendars: number;
  changed: number;
  failed: SyncFailure[];
}

/** The operator's IANA zone, read from the browser. */
export function browserZone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC";
}

function toEvent(
  dto: EventFields,
  ids: Pick<CalendarEvent, "id" | "eventId" | "recurring">,
): CalendarEvent {
  return {
    ...ids,
    calendarId: dto.calendarId,
    title: dto.title,
    start: dto.start,
    end: dto.end,
    location: dto.location ?? undefined,
    description: dto.description ?? undefined,
    allDay: dto.allDay,
    recurrence: toRecurrence(dto.rrule),
  };
}

const toOccurrence = (dto: OccurrenceOut): Occurrence => ({
  ...toEvent(dto, {
    id: dto.occurrenceId,
    eventId: dto.eventId,
    recurring: dto.recurring,
  }),
  originalStart: dto.originalStart,
  changed: dto.changed,
});

function toCalendar(dto: CalendarOut): Calendar {
  return {
    id: dto.id,
    name: dto.name,
    tone: dto.tone,
    synced: dto.synced,
    readOnly: dto.readOnly,
    lastSyncedAt: dto.lastSyncedAt ?? undefined,
  };
}

/* ── Calendars (the seam) ─────────────────────────────────────────────────── */

async function fetchCalendars(): Promise<Calendar[]> {
  const out = await api.get<{ items: CalendarOut[] }>("/calendar/calendars");
  return out.items.map(toCalendar);
}

const getCalendars = query(fetchCalendars, "calendar:calendars");

export function useCalendars(): Accessor<Calendar[]> {
  return createMemo(() => getCalendars());
}

export function refreshCalendars(): void {
  revalidate(getCalendars.key);
}

/** Adds a calendar that lives only here, not linked to a server. */
export async function createLocalCalendar(name: string): Promise<void> {
  await api.post("/calendar/calendars", { name });
  refreshCalendars();
}

/* ── Events (the seam) ────────────────────────────────────────────────────── */

/** ISO instants bounding what to load. Recurrences are expanded inside it, so the window
 *  is what keeps an open-ended rule finite. */
export interface EventWindow {
  start: string;
  end: string;
}

async function fetchEvents(start: string, end: string): Promise<Occurrence[]> {
  const out = await api.get<{ items: OccurrenceOut[] }>(
    `/calendar/occurrences?start=${encodeURIComponent(start)}&end=${encodeURIComponent(end)}`,
  );
  return out.items.map(toOccurrence);
}

const getCalendarEvents = query(fetchEvents, "calendar:events");

export function useCalendarEvents(
  window: Accessor<EventWindow>,
): Accessor<Occurrence[]> {
  return createMemo(() => {
    const w = window();
    return getCalendarEvents(w.start, w.end);
  });
}

export function refreshCalendarEvents(): void {
  revalidate(getCalendarEvents.key);
}

/** The stored event behind an occurrence. A series' times are its first occurrence's,
 *  which is what an edit to it changes. */
export async function fetchStoredEvent(eventId: string): Promise<StoredEvent> {
  const dto = await api.get<EventOut>(`/calendar/events/${eventId}`);
  const changedDates = dto.changedDates.length;
  const stored = toEvent(dto, {
    id: dto.id,
    eventId: dto.id,
    recurring: dto.rrule !== null || changedDates > 0,
  });
  return { ...stored, changedDates };
}

/* ── Mutations ────────────────────────────────────────────────────────────── */

export async function createEvent(input: NewEvent): Promise<void> {
  await api.post("/calendar/events", input);
  refreshCalendarEvents();
}

/** Changes a stored event, on its server too; a series changes as a whole. */
export async function updateEvent(
  eventId: string,
  patch: EventPatch,
): Promise<void> {
  try {
    await api.patch(`/calendar/events/${eventId}`, patch);
  } finally {
    // A failed move to another calendar can come after the other changes were saved.
    refreshCalendarEvents();
  }
}

const PRECONDITION_REQUIRED = 428;

/** The dates a refused edit of a series would delete, or `null` for any other failure. */
export function lostDatesOf(err: unknown): LostDate[] | null {
  if (!isApiError(err) || err.status !== PRECONDITION_REQUIRED) return null;
  const body = err.body as { changedDates?: LostDate[] } | null | undefined;
  return body?.changedDates?.length ? body.changedDates : null;
}

/** Deletes a stored event, every occurrence of a series included. One that was synced is
 *  deleted from its server too. */
export async function deleteEvent(eventId: string): Promise<void> {
  await api.del(`/calendar/events/${eventId}`);
  refreshCalendarEvents();
}

const occurrencePath = (date: Occurrence): string =>
  `/calendar/events/${date.eventId}/occurrences?originalStart=${encodeURIComponent(date.originalStart)}`;

/** Changes one occurrence, on its server too, and leaves the rest of its series. */
export async function updateOccurrence(
  date: Occurrence,
  patch: OccurrencePatch,
): Promise<void> {
  try {
    await api.patch(occurrencePath(date), patch);
  } finally {
    // A server's lost answer can leave the change made.
    refreshCalendarEvents();
  }
}

/** Deletes one occurrence, from its server too, and leaves the rest of its series. */
export async function deleteOccurrence(date: Occurrence): Promise<void> {
  await api.del(occurrencePath(date));
  refreshCalendarEvents();
}

/** Syncs every calendar linked to a server (`CAL-2`). */
export async function syncCalendars(): Promise<SyncAllOut> {
  const result = await api.post<SyncAllOut>("/calendar/sync");
  refreshCalendars();
  refreshCalendarEvents();
  return result;
}

/** Reads a phrase into an event (`CAL-3`) without storing it. */
export async function parseEventPhrase(
  phrase: string,
): Promise<Omit<NewEvent, "calendarId">> {
  const draft = await api.post<DraftOut>("/calendar/parse", {
    phrase,
    timezone: browserZone(),
  });
  return {
    title: draft.title,
    start: draft.start,
    end: draft.end,
    allDay: draft.allDay,
    timezone: draft.timezone,
    location: draft.location ?? undefined,
    description: draft.description ?? undefined,
    rrule: draft.rrule ?? undefined,
  };
}
