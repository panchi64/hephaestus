/** Routines (scheduled tasks) feature data contracts — mirrors the backend wire contract
 *  (`ScheduledTask`/`TaskRun`, `routes/tasks.py`) camelCase-for-camelCase. */

export type TaskKind = "agent" | "reminder";
export type ScheduleType = "once" | "interval" | "cron" | "webhook";
export type OutputChannel = "chat" | "notification";
export type TaskRunOutcome =
  "ok" | "error" | "blocked" | "cancelled" | "skipped";

/** Exactly one of `runAt`/`everySeconds`/`cron` is meaningful, selected by `type`;
 *  a `webhook` routine uses none of them (it fires only on its hook route). */
export interface TaskSchedule {
  type: ScheduleType;
  /** ISO timestamp — `once` only. */
  runAt?: string;
  /** Interval length in seconds — `interval` only. */
  everySeconds?: number;
  /** Raw cron expression — `cron` only. */
  cron?: string;
  /** IANA zone a cron's fields are read in. */
  timezone: string;
}

export interface ScheduledTask {
  id: string;
  kind: TaskKind;
  title: string;
  prompt: string;
  schedule: TaskSchedule;
  output: OutputChannel;
  /** Agent the routine runs as; null is the default agent. */
  agentName: string | null;
  /** False while an agent's draft waits on the operator — it never fires until
   *  approved. */
  approved: boolean;
  /** The thread its latest run opened. */
  conversationId: string | null;
  /** Next fire times as ISO instants; empty for drafts and webhooks. */
  upcoming: string[];
  /** How its latest runs ended, newest first. */
  recentRuns: RecentRun[];
  /** `ApprovalGrant.tool_name` scopes granted to each unattended run; sensitive actions
   *  outside them still park. */
  preAuthorized: string[];
  enabled: boolean;
  createdAt: string;
  updatedAt: string;
  lastRunAt?: string;
  nextRunAt?: string;
  /** Absolute, ready-to-copy URL — present only for `schedule.type === "webhook"`
   *  tasks. `data.ts` composes it from the backend's relative path. */
  webhookUrl?: string;
}

/** A run as its routine's row shows it. */
export type RecentRun = Pick<TaskRun, "startedAt" | "outcome">;

export interface TaskRun {
  id: string;
  taskId: string;
  /** Set only for an `agent` task's execution — the Run it drove. */
  runId?: string;
  conversationId?: string;
  startedAt: string;
  finishedAt?: string;
  /** Null while the execution is live; never null once `finishedAt` is set. */
  outcome: TaskRunOutcome | null;
  summary?: string;
}

/** A tool a task may pre-authorize, from `GET /tools/approval-scopes`, named as in
 *  `ApprovalGrant.tool_name`. Fetched because the operator's MCP servers and connectors add to it. */
export interface ApprovalScope {
  name: string;
  category: string;
  description: string;
}

/** A routine a published plugin offers; using one prefills the create form. */
export interface RoutineTemplate {
  plugin: string;
  name: string;
  title: string;
  prompt: string;
  schedule: TaskSchedule;
  agentName: string | null;
}

/** What `POST /tasks/parse-schedule` reads out of a phrase; nothing is saved. */
export interface ParsedSchedule {
  schedule: TaskSchedule;
  upcoming: string[];
}
