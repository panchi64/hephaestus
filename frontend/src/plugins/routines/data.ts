import { query, revalidate } from "@solidjs/router";
import { createEffect, createMemo, type Accessor } from "solid-js";
import type { DraftRow } from "~/features/library";
import { privateUnlocked } from "~/features/private";
import { api, isApiError } from "~/lib/api";
import { createAppRoot } from "~/lib/appRoot";
import { apiUrl } from "~/lib/config";
import type {
  ApprovalScope,
  OutputChannel,
  ParsedSchedule,
  RoutineTemplate,
  ScheduledTask,
  TaskKind,
  TaskRun,
  TaskSchedule,
} from "./model";

/** `ScheduledTask` DTO as the backend actually sends it — identical to the seam
 *  type except `webhookUrl` arrives as a path relative to the API origin. */
interface TaskOut extends Omit<ScheduledTask, "webhookUrl"> {
  webhookUrl?: string;
}

/** Compose the absolute, ready-to-copy webhook URL from the backend's relative
 *  path (present only on `webhook`-type tasks). */
function toTask(dto: TaskOut): ScheduledTask {
  return {
    ...dto,
    webhookUrl: dto.webhookUrl ? apiUrl(dto.webhookUrl) : undefined,
  };
}

/* ── List (the seam) ──────────────────────────────────────────────────────── */

async function fetchTasks(): Promise<ScheduledTask[]> {
  const { items } = await api.get<{ items: TaskOut[] }>("/tasks");
  return items.map(toTask);
}

const getTasks = query(fetchTasks, "routine-tasks");

export function useScheduledTasks(): Accessor<ScheduledTask[]> {
  return createMemo(() => getTasks());
}

/** Invalidate the list after a mutation. */
export function refreshTasks(): void {
  void revalidate(getTasks.key);
}

/* ── Plugin templates ─────────────────────────────────────────────────────── */

const getTemplates = query(async () => {
  const { items } = await api.get<{ items: RoutineTemplate[] }>(
    "/tasks/templates",
  );
  return items;
}, "routine-templates");

/** Routine templates offered by published plugins. */
export function useRoutineTemplates(): Accessor<RoutineTemplate[]> {
  return createMemo(() => getTemplates());
}

/* ── Pre-authorization scopes ─────────────────────────────────────────────── */

/** The tools this workspace can pause a run for, as the backend derives them.
 *
 *  Fetched, never listed here: the operator's external tools are named from the
 *  MCP servers and connectors *they* registered, so the set only exists at
 *  runtime. A hard-coded list would offer scopes that don't apply and silently
 *  omit every tool added after it was written — which is exactly what the list
 *  this replaced had done. */
const getApprovalScopes = query(
  () => api.get<ApprovalScope[]>("/tools/approval-scopes"),
  "routine-approval-scopes",
);

export function useApprovalScopes(): Accessor<ApprovalScope[]> {
  return createMemo(() => getApprovalScopes());
}

/* ── Run history (per task, fetched lazily on expand) ─────────────────────── */

const RUNS_LIMIT = 50;

const getTaskRuns = query(async (id: string | null): Promise<TaskRun[]> => {
  if (!id) return [];
  const { items } = await api.get<{ items: TaskRun[] }>(
    `/tasks/${id}/runs?limit=${RUNS_LIMIT}`,
  );
  return items;
}, "routine-task-runs");

// The Private area's lock decides whether private threads and their runs are named here.
// App-wide, so a cached read from before a change is not shown when the page next mounts.
createAppRoot(() =>
  createEffect(
    privateUnlocked,
    () => {
      refreshTasks();
      void revalidate(getTaskRuns.key);
    },
    { defer: true },
  ),
);

/** A task's run history, read per task (`GET /tasks/{id}/runs`) when a row expands. `runTaskNow` revalidates it. */
export function useTaskRuns(taskId: () => string | null): Accessor<TaskRun[]> {
  return createMemo(() => getTaskRuns(taskId()));
}

/* ── Mutations ─────────────────────────────────────────────────────────────── */

export interface TaskInput {
  kind: TaskKind;
  title: string;
  prompt: string;
  schedule: TaskSchedule;
  output: OutputChannel;
  agentName: string | null;
  preAuthorized: string[];
}

export async function createTask(input: TaskInput): Promise<ScheduledTask> {
  const dto = await api.post<TaskOut>("/tasks", input);
  refreshTasks();
  return toTask(dto);
}

export type TaskPatch = Partial<TaskInput> & { enabled?: boolean };

export async function updateTask(
  id: string,
  patch: TaskPatch,
): Promise<ScheduledTask> {
  const dto = await api.patch<TaskOut>(`/tasks/${id}`, patch);
  refreshTasks();
  return toTask(dto);
}

export async function deleteTask(id: string): Promise<void> {
  await api.del(`/tasks/${id}`);
  refreshTasks();
}

export async function runTaskNow(id: string): Promise<{ taskRunId: string }> {
  const res = await api.post<{ taskRunId: string }>(`/tasks/${id}/run_now`);
  void revalidate(getTaskRuns.key);
  refreshTasks(); // picks up the new lastRunAt/nextRunAt once it settles
  return res;
}

/** Rotate a webhook task's credential — the unguessable token is the sole
 *  credential (there is no separate secret/signature), so rotation is just a
 *  targeted PATCH that asks the backend to replace it and hand back the new
 *  URL. Only meaningful for `schedule.type === "webhook"` tasks. `rotateWebhookToken`
 *  is a one-shot action flag on `PATCH /tasks/{id}` (`routes/tasks.py`'s
 *  `TaskPatch.rotate_webhook_token`), not a stored field. */
export async function rotateWebhook(id: string): Promise<ScheduledTask> {
  const dto = await api.patch<TaskOut>(`/tasks/${id}`, {
    rotateWebhookToken: true,
  });
  refreshTasks();
  return toTask(dto);
}

/** Publish an agent-drafted routine so it starts firing. */
export async function approveTask(id: string): Promise<ScheduledTask> {
  const dto = await api.post<TaskOut>(`/tasks/${id}/approve`);
  refreshTasks();
  return toTask(dto);
}

const getDrafts = query(
  () => api.get<DraftRow[]>("/tasks/drafts"),
  "routine-drafts",
);

/** Routines Talos wrote in `~/drafts/routines`. */
export function useRoutineDrafts(): Accessor<DraftRow[]> {
  return createMemo(() => getDrafts());
}

/** Publish what Talos drafted as an approved routine. */
export async function publishRoutineDraft(
  name: string,
  digest: string,
): Promise<ScheduledTask> {
  const dto = await api.post<TaskOut>(
    `/tasks/drafts/${encodeURIComponent(name)}/publish`,
    { digest },
  );
  void revalidate(getDrafts.key);
  refreshTasks();
  return toTask(dto);
}

export async function discardRoutineDraft(name: string): Promise<void> {
  await api.del(`/tasks/drafts/${encodeURIComponent(name)}`);
  void revalidate(getDrafts.key);
}

/** Read a natural-language phrase into a schedule and its next fire times.
 *  Nothing is saved. */
export async function parseSchedule(
  phrase: string,
  timezone: string,
): Promise<ParsedSchedule> {
  return api.post<ParsedSchedule>("/tasks/parse-schedule", {
    phrase,
    timezone,
  });
}

/** The backend's message for a failure, verbatim; `fallback` covers a
 *  transport failure that produced none. */
export function taskErrorMessage(err: unknown, fallback: string): string {
  return isApiError(err) ? err.detail : fallback;
}
