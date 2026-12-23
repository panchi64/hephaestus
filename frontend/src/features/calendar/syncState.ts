import { compactAge, parseInstant } from "~/lib/format";
import type { Calendar, SyncFailure } from "./model";

export interface SyncReading {
  label: string;
  tone: "bright" | "dim" | "alert";
  /** Why the last sync failed. */
  reason?: string;
}

const LOCAL: SyncReading = { label: "Local only", tone: "dim" };
const FAILED: SyncReading = { label: "Sync failed", tone: "alert" };

/** The failures as one toast, each with its reason. */
export const failureText = (failed: SyncFailure[]): string =>
  failed.map((f) => `Couldn't sync ${f.name}: ${f.reason}`).join(". ");

function lastSync(iso: string | undefined, now: Date): SyncReading {
  const age = iso && compactAge(iso, now);
  if (!age) return { label: "Not synced yet", tone: "dim" };
  return {
    label: age === "now" ? "Synced just now" : `Synced ${age} ago`,
    tone: "bright",
  };
}

/** One calendar's sync state, given what the last sync couldn't do. */
export function calendarSync(
  calendar: Calendar,
  failed: SyncFailure[],
  now: Date,
): SyncReading {
  if (!calendar.synced) return LOCAL;
  const failure = failed.find((f) => f.id === calendar.id);
  if (failure) return { ...FAILED, reason: failure.reason };
  return lastSync(calendar.lastSyncedAt, now);
}

/** The state of all the calendars together: a failure first, else the calendar that has
 *  gone longest without a sync. */
export function overallSync(
  calendars: Calendar[],
  failed: SyncFailure[],
  now: Date,
): SyncReading {
  if (calendars.length === 0) return { label: "No calendars", tone: "dim" };
  const linked = calendars.filter((c) => c.synced);
  if (linked.length === 0) return LOCAL;
  if (linked.some((c) => failed.some((f) => f.id === c.id))) return FAILED;
  const at = (c: Calendar) =>
    c.lastSyncedAt ? parseInstant(c.lastSyncedAt) : -Infinity;
  const oldest = linked.reduce((a, b) => (at(b) < at(a) ? b : a));
  return lastSync(oldest.lastSyncedAt, now);
}
