import type { RecurrenceChoice, RecurrenceRule } from "./model";

const RULES: Record<Exclude<RecurrenceChoice, "none">, string> = {
  daily: "FREQ=DAILY",
  weekly: "FREQ=WEEKLY",
  weekdays: "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR",
  monthly: "FREQ=MONTHLY",
};

const LABELS: Record<RecurrenceRule, string> = {
  none: "Doesn't repeat",
  daily: "Daily",
  weekly: "Weekly",
  weekdays: "Weekdays",
  monthly: "Monthly",
  custom: "Custom",
};

const CHOICES: RecurrenceChoice[] = [
  "none",
  "daily",
  "weekly",
  "weekdays",
  "monthly",
];

// These parts leave the plain rule's dates as they are.
const NEUTRAL_PARTS = /^(INTERVAL=1|WKST=[A-Z]{2})$/;

const parts = (rrule: string): string =>
  rrule
    .toUpperCase()
    .replace(/^RRULE:/, "")
    .split(";")
    .filter((part) => part && !NEUTRAL_PARTS.test(part))
    .sort()
    .join(";");

/** A stored rule as the picker's choice. One the picker can't express, such as a rule with
 *  an end or an interval, is `custom` and never the nearest choice. */
export function toRecurrence(rrule: string | null): RecurrenceRule {
  if (!rrule) return "none";
  const rule = parts(rrule);
  for (const choice of CHOICES)
    if (choice !== "none" && parts(RULES[choice]) === rule) return choice;
  return "custom";
}

/** The rule the backend stores for a choice; none for an event that doesn't repeat. */
export function toRrule(choice: RecurrenceRule): string | undefined {
  return choice === "none" || choice === "custom" ? undefined : RULES[choice];
}

export const recurrenceLabel = (rule: RecurrenceRule): string => LABELS[rule];

/** The picker's options. `custom` is offered only to an event that already has one. */
export function recurrenceOptions(
  current: RecurrenceRule,
): { value: RecurrenceRule; label: string }[] {
  const values: RecurrenceRule[] =
    current === "custom" ? [...CHOICES, "custom"] : CHOICES;
  return values.map((value) => ({ value, label: LABELS[value] }));
}
