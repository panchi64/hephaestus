/** Schedule helpers shared by the routine form and the routine list. */
import { dateTime, parseInstant } from "~/lib/format";
import { cronWords } from "./cronWords";
import type { ScheduledTask, TaskSchedule } from "./model";

export type IntervalUnit = "seconds" | "minutes" | "hours" | "days";

export const UNIT_SECONDS: Record<IntervalUnit, number> = {
  seconds: 1,
  minutes: 60,
  hours: 3600,
  days: 86400,
};

/** An interval in the largest unit that divides it evenly. */
export function secondsToValueUnit(seconds: number): {
  value: string;
  unit: IntervalUnit;
} {
  const units: IntervalUnit[] = ["days", "hours", "minutes", "seconds"];
  for (const unit of units) {
    const size = UNIT_SECONDS[unit];
    if (seconds % size === 0) return { value: String(seconds / size), unit };
  }
  return { value: String(seconds), unit: "seconds" };
}

/** A backend instant as a `datetime-local` value, which is local wall-clock time. */
export function isoToLocalInput(iso: string): string {
  const d = new Date(parseInstant(iso));
  if (Number.isNaN(d.getTime())) return "";
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(d.getHours())}:${pad(d.getMinutes())}`;
}

/** A shape check for early feedback; the backend is the validation authority. */
export const CRON_PATTERN =
  /^[\d*,\-/]+\s+[\d*,\-/]+\s+[\d*,\-/]+\s+[\d*,\-/]+\s+[\d*,\-/]+$/;

/** Aliases such as `Etc/UTC` and `UTC` name one zone. */
function canonicalZone(zone: string): string {
  if (/^(Etc\/)?(UTC|GMT)$/.test(zone)) return "UTC";
  try {
    return new Intl.DateTimeFormat("en-US", {
      timeZone: zone,
    }).resolvedOptions().timeZone;
  } catch {
    return zone;
  }
}

/** A schedule in words. A cron's zone is named when it isn't the browser's, and a cron
 *  with no exact sentence reads as itself. */
export function humanizeSchedule(
  schedule: TaskSchedule,
  localZone: string = browserTimezone(),
): string {
  switch (schedule.type) {
    case "once":
      return schedule.runAt ? `Once on ${dateTime(schedule.runAt)}` : "Once";
    case "interval": {
      if (!schedule.everySeconds) return "At an interval";
      const { value, unit } = secondsToValueUnit(schedule.everySeconds);
      return value === "1"
        ? `Every ${unit.slice(0, -1)}`
        : `Every ${value} ${unit}`;
    }
    case "cron": {
      if (!schedule.cron) return "On a cron schedule";
      const zone = schedule.timezone;
      const elsewhere =
        zone && canonicalZone(zone) !== canonicalZone(localZone);
      const words = cronWords(schedule.cron) ?? schedule.cron;
      return elsewhere ? `${words} (${zone})` : words;
    }
    case "webhook":
      return "When its webhook is called";
  }
}

/** The browser's IANA zone — the default a new schedule is read in. */
export function browserTimezone(): string {
  return Intl.DateTimeFormat().resolvedOptions().timeZone;
}

/** An agent's draft that has not been approved never fires. */
export function isDraft(task: Pick<ScheduledTask, "approved">): boolean {
  return !task.approved;
}

/** Picker value for the default agent (stored as null). */
export const DEFAULT_AGENT_VALUE = "";

export const DEFAULT_AGENT_LABEL = "Default agent";

export function agentLabel(agentName: string | null): string {
  return agentName ?? DEFAULT_AGENT_LABEL;
}

/** Picker options: the default agent, then each name; a current agent that is no
 *  longer listed (unpublished since) stays selectable so an edit keeps it. */
export function agentOptions(
  names: readonly string[],
  current: string | null,
): { value: string; label: string }[] {
  const all =
    current !== null && !names.includes(current) ? [...names, current] : names;
  return [
    { value: DEFAULT_AGENT_VALUE, label: DEFAULT_AGENT_LABEL },
    ...all.map((name) => ({ value: name, label: name })),
  ];
}

/** The picker value to the stored `agentName`. */
export function agentFromValue(value: string): string | null {
  return value === DEFAULT_AGENT_VALUE ? null : value;
}
