/** Calendar feature data contracts. */

/** The repetitions the picker offers, plus `custom` for a stored rule it can't express,
 *  such as an imported series. */
export type RecurrenceRule =
  "none" | "daily" | "weekly" | "monthly" | "weekdays" | "custom";

export type RecurrenceChoice = Exclude<RecurrenceRule, "custom">;

export interface Calendar {
  id: string;
  name: string;
  /** Picks the calendar's mark; never shown as a colour. */
  tone: "nominal" | "info" | "warn" | "alert";
  /** Linked to a CalDAV server. */
  synced: boolean;
  /** Its server doesn't take changes, so a sync undoes edits made here. */
  readOnly: boolean;
  lastSyncedAt?: string;
}

/** A calendar the last sync couldn't do, with the backend's reason. */
export interface SyncFailure {
  id: string;
  name: string;
  reason: string;
}

/** A stored event, or one dated occurrence of a series. */
export interface CalendarEvent {
  /** Names this occurrence. `eventId` names the event it belongs to. */
  id: string;
  eventId: string;
  calendarId: string;
  title: string;
  /** An instant; for an all-day event, UTC midnight of its first day. */
  start: string;
  /** An instant; for an all-day event, UTC midnight of the day after its last. */
  end: string;
  location?: string;
  recurrence: RecurrenceRule;
  /** Whether this is one occurrence of a series. */
  recurring: boolean;
  allDay: boolean;
  description?: string;
}

/** One dated occurrence, or the only one of an event that doesn't repeat. */
export interface Occurrence extends CalendarEvent {
  /** Names the date within its series, and stays the same when the date is moved. */
  originalStart: string;
  /** It was changed on its own. */
  changed: boolean;
}

/** An event as it is stored. A series' times are its first occurrence's. */
export interface StoredEvent extends CalendarEvent {
  /** How many dates of the series were changed on their own. */
  changedDates: number;
}

/** An event to create, with times as the backend stores them. */
export interface NewEvent {
  calendarId: string;
  title: string;
  start: string;
  end: string;
  allDay: boolean;
  /** The IANA zone whose clock a repeating event follows. */
  timezone: string;
  location?: string;
  description?: string;
  rrule?: string;
}

/** The changed fields of an event. An absent field is left as it is. */
export type EventPatch = Partial<NewEvent> & {
  clearRrule?: true;
  /** The dates changed on their own that may go, by original start. */
  dropChangedDates?: string[];
};

/** A date changed on its own that a series' new schedule has no place for. */
export interface LostDate extends Pick<CalendarEvent, "start" | "allDay"> {
  /** Names the date within its series; `start` is where it shows. */
  originalStart: string;
}

/** The changed fields of one date of a series. The rest belong to the series. */
export type OccurrencePatch = Omit<
  EventPatch,
  "calendarId" | "rrule" | "clearRrule" | "dropChangedDates"
>;

export type CalendarMarkPattern = "filled" | "hollow" | "hatched" | "crossed";

const MARK_PATTERN: Record<Calendar["tone"], CalendarMarkPattern> = {
  nominal: "filled",
  info: "hollow",
  warn: "hatched",
  alert: "crossed",
};

/** The grayscale fill pattern that identifies a calendar in place of a hue. */
export function calendarMarkPattern(
  tone: Calendar["tone"],
): CalendarMarkPattern {
  return MARK_PATTERN[tone];
}
