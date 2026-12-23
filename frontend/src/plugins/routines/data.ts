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

/** As the backend sends it: `webhookUrl` is a path relative to the API origin. */
interface TaskOut extends Omit<ScheduledTask, "webhookUrl"> {
  webhookUrl?: string;
}

function toTask(dto: TaskOut): ScheduledTask {
  return {
    ...dto,
    webhookUrl: dto.webhookUrl ? apiUrl(dto.webhookUrl) : undefined,
  };
}

async function fetchTasks(): Promise<ScheduledTask[]> {
  const { items } = await api.get<{ items: TaskOut[] }>("/tasks");
  return items.map(toTask);
}

const getTasks = query(fetchTasks, "routine-tasks");

export function useScheduledTasks(): Accessor<ScheduledTask[]> {
  return createMemo(() => getTasks());
}

export function refreshTasks(): void {
  void revalidate(getTasks.key);
}

const getTemplates = query(async () => {
  const { items } = await api.get<{ items: RoutineTemplate[] }>(
    "/tasks/templates",
  );
  return items;
}, "routine-templates");

export function useRoutineTemplates(): Accessor<RoutineTemplate[]> {
  return createMemo(() => getTemplates());
}

export function refreshRoutineTemplates(): void {
  void revalidate(getTemplates.key);
}

/** The tools a run can pause for. Fetched, since external tools are named from the MCP
 *  servers and connectors the operator registers. */
const getApprovalScopes = query(
  () => api.get<ApprovalScope[]>("/tools/approval-scopes"),
  "routine-approval-scopes",
);

export function useApprovalScopes(): Accessor<ApprovalScope[]> {
  return createMemo(() => getApprovalScopes());
}

export function refreshApprovalScopes(): void {
  void revalidate(getApprovalScopes.key);
}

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
      refreshTaskRuns();
    },
    { defer: true },
  ),
);

/** A routine's run history, read when its row expands. */
export function useTaskRuns(taskId: () => string | null): Accessor<TaskRun[]> {
  return createMemo(() => getTaskRuns(taskId()));
}

export function refreshTaskRuns(): void {
  void revalidate(getTaskRuns.key);
}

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
  refreshTaskRuns();
  refreshTasks();
  return res;
}

/** Replace a webhook routine's token, its only credential. `rotateWebhookToken` is an
 *  action flag, not a stored field. */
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

export function refreshRoutineDrafts(): void {
  void revalidate(getDrafts.key);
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

/** What failed, then the backend's reason when it gave one. */
export function taskErrorMessage(err: unknown, summary: string): string {
  return isApiError(err) ? `${summary}. ${err.detail}` : `${summary}.`;
}
