/** The routine form's fields, and the mapping between them and the wire contract. */
import type { TaskInput } from "./data";
import type {
  OutputChannel,
  RoutineTemplate,
  ScheduledTask,
  ScheduleType,
  TaskKind,
} from "./model";
import {
  agentFromValue,
  browserTimezone,
  CRON_PATTERN,
  DEFAULT_AGENT_VALUE,
  isoToLocalInput,
  secondsToValueUnit,
  UNIT_SECONDS,
  type IntervalUnit,
} from "./schedule";

export interface FormState {
  kind: TaskKind;
  title: string;
  prompt: string;
  scheduleType: ScheduleType;
  runAtLocal: string;
  intervalValue: string;
  intervalUnit: IntervalUnit;
  cron: string;
  timezone: string;
  phrase: string;
  parsing: boolean;
  parseError: string;
  upcoming: string[];
  output: OutputChannel;
  agent: string;
  scopes: Set<string>;
  titleError: string;
  scheduleError: string;
  saving: boolean;
}

export function blankForm(): FormState {
  return {
    kind: "agent",
    title: "",
    prompt: "",
    scheduleType: "cron",
    runAtLocal: "",
    intervalValue: "1",
    intervalUnit: "hours",
    cron: "",
    timezone: browserTimezone(),
    phrase: "",
    parsing: false,
    parseError: "",
    upcoming: [],
    output: "chat",
    agent: DEFAULT_AGENT_VALUE,
    scopes: new Set(),
    titleError: "",
    scheduleError: "",
    saving: false,
  };
}

export function formFromTask(task: ScheduledTask): FormState {
  const { schedule } = task;
  const interval =
    schedule.type === "interval" && schedule.everySeconds
      ? secondsToValueUnit(schedule.everySeconds)
      : null;
  const blank = blankForm();
  return {
    ...blank,
    kind: task.kind,
    title: task.title,
    prompt: task.prompt,
    scheduleType: schedule.type,
    runAtLocal: schedule.runAt ? isoToLocalInput(schedule.runAt) : "",
    intervalValue: interval?.value ?? blank.intervalValue,
    intervalUnit: interval?.unit ?? blank.intervalUnit,
    cron: schedule.cron ?? "",
    timezone: schedule.timezone || blank.timezone,
    upcoming: task.upcoming,
    output: task.output,
    agent: task.agentName ?? DEFAULT_AGENT_VALUE,
    scopes: new Set(task.preAuthorized),
  };
}

export function formFromTemplate(template: RoutineTemplate): FormState {
  return formFromTask({
    id: "",
    kind: "agent",
    title: template.title,
    prompt: template.prompt,
    schedule: template.schedule,
    output: "chat",
    agentName: template.agentName,
    approved: true,
    conversationId: null,
    upcoming: [],
    preAuthorized: [],
    enabled: true,
    createdAt: "",
    updatedAt: "",
  });
}

/** What the operator can edit, as one comparable string. */
export function formSnapshot(form: FormState): string {
  return JSON.stringify([
    form.kind,
    form.title,
    form.prompt,
    form.scheduleType,
    form.runAtLocal,
    form.intervalValue,
    form.intervalUnit,
    form.cron,
    form.timezone,
    form.phrase,
    form.output,
    form.agent,
    [...form.scopes].sort(),
  ]);
}

function scheduleError(form: FormState): string {
  if (form.scheduleType === "once") {
    return form.runAtLocal ? "" : "Pick a date and time.";
  }
  if (form.scheduleType === "interval") {
    const n = Number(form.intervalValue);
    return Number.isFinite(n) && n > 0 ? "" : "Enter a positive interval.";
  }
  if (form.scheduleType === "cron" && !CRON_PATTERN.test(form.cron.trim())) {
    return "Enter five space-separated fields, such as 0 8 * * *.";
  }
  return "";
}

export function formErrors(
  form: FormState,
): Pick<FormState, "titleError" | "scheduleError"> {
  return {
    titleError: form.title.trim() ? "" : "Enter a title.",
    scheduleError: scheduleError(form),
  };
}

function toSchedule(form: FormState): TaskInput["schedule"] {
  const timezone = form.timezone.trim() || browserTimezone();
  switch (form.scheduleType) {
    case "once":
      // A `datetime-local` value is wall-clock time in the operator's own zone.
      return {
        type: "once",
        runAt: new Date(form.runAtLocal).toISOString(),
        timezone,
      };
    case "interval":
      return {
        type: "interval",
        everySeconds:
          Number(form.intervalValue) * UNIT_SECONDS[form.intervalUnit],
        timezone,
      };
    case "cron":
      return { type: "cron", cron: form.cron.trim(), timezone };
    case "webhook":
      return { type: "webhook", timezone };
  }
}

/** A reminder drives no run, so it carries no agent and pre-authorizes nothing. */
export function toTaskInput(form: FormState): TaskInput {
  const isAgent = form.kind === "agent";
  return {
    kind: form.kind,
    title: form.title.trim(),
    prompt: form.prompt,
    schedule: toSchedule(form),
    output: form.output,
    agentName: isAgent ? agentFromValue(form.agent) : null,
    preAuthorized: isAgent ? [...form.scopes] : [],
  };
}
