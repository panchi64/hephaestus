import { query, revalidate } from "@solidjs/router";
import { createMemo, type Accessor } from "solid-js";
import { api, downloadContent, isApiError } from "~/lib/api";
import { ALL_PROJECTS, getProjectScope } from "~/lib/api/projectScope";
import { createSettled, type Settled } from "~/lib/settled";
import type { DraftRow } from "~/features/library";
import type {
  Agent,
  AgentClass,
  AgentClasses,
  AgentSource,
  AgentWorkspace,
  AgentWrite,
  PermissionCeiling,
} from "./model";

/* ── Backend DTO → seam type ──────────────────────────────────────────────── */

export interface AgentOut {
  id: string;
  name: string;
  description: string;
  agent_class: string;
  instructions: string;
  endpoint_id: string | null;
  model: string | null;
  tools: string[] | null;
  deny_tools: string[];
  permission_ceiling: PermissionCeiling | null;
  workspace: AgentWorkspace;
  can_delegate: boolean;
  max_depth: number | null;
  delegable: boolean;
  launchable: boolean;
  required: string[];
  source: AgentSource;
  published: boolean;
  active: boolean;
  editable: boolean;
}

export function toAgent(dto: AgentOut): Agent {
  return {
    id: dto.id,
    name: dto.name,
    description: dto.description,
    agentClass: dto.agent_class,
    instructions: dto.instructions,
    endpointId: dto.endpoint_id,
    model: dto.model,
    tools: dto.tools,
    denyTools: dto.deny_tools,
    permissionCeiling: dto.permission_ceiling,
    workspace: dto.workspace,
    canDelegate: dto.can_delegate,
    maxDepth: dto.max_depth,
    delegable: dto.delegable,
    launchable: dto.launchable,
    required: dto.required,
    source: dto.source,
    published: dto.published,
    active: dto.active,
    editable: dto.editable,
  };
}

/** The project whose file-declared agents the listing should include: the
 *  operator's active scope, unless it is deliberately unscoped. */
export function activeProjectId(): string | undefined {
  const scope = getProjectScope();
  return scope && scope !== ALL_PROJECTS ? scope : undefined;
}

export function agentsPath(projectId: string | undefined): string {
  return projectId
    ? `/agents?project_id=${encodeURIComponent(projectId)}`
    : "/agents";
}

/* ── List ─────────────────────────────────────────────────────────────────── */

async function fetchAgents(project: string): Promise<Agent[]> {
  const rows = await api.get<AgentOut[]>(agentsPath(project || undefined));
  return rows.map(toAgent);
}

const getAgents = query(fetchAgents, "agents:list");

export function useAgents(
  projectId: Accessor<string | undefined> = activeProjectId,
): Accessor<Agent[]> {
  return createMemo(() => getAgents(projectId() ?? ""));
}

/** The listing for a control that is already on screen; never waits. */
export function useAgentsSettled(
  projectId: Accessor<string | undefined> = activeProjectId,
): Settled<Agent[]> {
  return createSettled(useAgents(projectId));
}

export function refreshAgents(): void {
  revalidate(getAgents.key);
}

/* ── Classes ──────────────────────────────────────────────────────────────── */

interface AgentClassesOut {
  classes: AgentClass[];
  max_depth: number;
  default_class: string;
}

let classesRequest: Promise<AgentClasses> | null = null;

/** The class table is fixed for the life of the backend, so one request serves every
 *  screen; a failed one is dropped so the next mount retries. */
function fetchAgentClasses(): Promise<AgentClasses> {
  classesRequest ??= api
    .get<AgentClassesOut>("/agents/classes")
    .then((dto) => ({
      classes: dto.classes,
      maxDepth: dto.max_depth,
      defaultClass: dto.default_class,
    }))
    .catch((err: unknown) => {
      classesRequest = null;
      throw err;
    });
  return classesRequest;
}

export function useAgentClasses(): Accessor<AgentClasses> {
  return createMemo(() => fetchAgentClasses());
}

/** The class table for a dialog or form that is already on screen; never waits. */
export function useAgentClassesSettled(): Settled<AgentClasses> {
  return createSettled(useAgentClasses());
}

/* ── Detail ───────────────────────────────────────────────────────────────── */

async function fetchAgent(id: string): Promise<Agent | undefined> {
  try {
    return toAgent(
      await api.get<AgentOut>(`/agents/${encodeURIComponent(id)}`),
    );
  } catch (err) {
    if (isApiError(err) && err.status === 404) return undefined;
    throw err;
  }
}

const getAgent = query(fetchAgent, "agents:detail");

/** Single agent for the editor. Resolves `undefined` for an unknown id. */
export function useAgentDetail(
  id: Accessor<string>,
): Accessor<Agent | undefined> {
  return createMemo(() => getAgent(id()));
}

/** Refetches the open agent after a change made outside this module. */
export function refreshAgentDetail(): void {
  refreshAll();
}

function refreshAll(): void {
  revalidate([getAgents.key, getAgent.key]);
}

/* ── Mutations ────────────────────────────────────────────────────────────── */

/** Always lands as a draft. */
export async function createAgent(body: AgentWrite): Promise<Agent> {
  const dto = await api.post<AgentOut>("/agents", body);
  refreshAll();
  return toAgent(dto);
}

export async function updateAgent(
  id: string,
  patch: AgentWrite,
): Promise<Agent> {
  const dto = await api.patch<AgentOut>(
    `/agents/${encodeURIComponent(id)}`,
    patch,
  );
  refreshAll();
  return toAgent(dto);
}

/** Pin the model any agent runs on, built-in and project agents included; both
 *  null clears the pin. A non-tool-calling endpoint is a 422. */
export async function setAgentModel(
  id: string,
  pin: { endpoint_id: string | null; model: string | null },
): Promise<Agent> {
  const dto = await api.put<AgentOut>(
    `/agents/${encodeURIComponent(id)}/model`,
    pin,
  );
  refreshAll();
  return toAgent(dto);
}

export async function setAgentPublished(
  id: string,
  published: boolean,
): Promise<Agent> {
  const dto = await api.post<AgentOut>(
    `/agents/${encodeURIComponent(id)}/${published ? "publish" : "unpublish"}`,
  );
  refreshAll();
  return toAgent(dto);
}

export async function deleteAgent(id: string): Promise<void> {
  await api.del(`/agents/${encodeURIComponent(id)}`);
  refreshAll();
}

/* ── Document, import, export ─────────────────────────────────────────────── */

/** The agent as its `.md` file — frontmatter and instructions. Works for any
 *  id, including declared ones such as `builtin:reviewer`. */
export async function getAgentDocument(id: string): Promise<string> {
  const doc = await api.get<{ content: string }>(
    `/agents/${encodeURIComponent(id)}/document`,
  );
  return doc.content;
}

/** Rewrite a stored agent from its edited file. A rejection is a 422 naming
 *  the field (`file` for text that is not an agent file at all). */
export async function putAgentDocument(
  id: string,
  content: string,
): Promise<Agent> {
  const dto = await api.put<AgentOut>(
    `/agents/${encodeURIComponent(id)}/document`,
    { content },
  );
  refreshAll();
  return toAgent(dto);
}

/** Import an agent `.md` file. The result is always a draft. */
export async function importAgent(file: File): Promise<Agent> {
  const form = new FormData();
  form.append("file", file, file.name);
  const dto = await api.postForm<AgentOut>("/agents/import", form);
  refreshAll();
  return toAgent(dto);
}

/** Download the agent as `<name>.md`. */
export async function exportAgent(id: string, name: string): Promise<void> {
  await downloadContent(
    `/agents/${encodeURIComponent(id)}/export`,
    `${name}.md`,
  );
}

/* ── Drafts Talos wrote (~/drafts/agents) ─────────────────────────────────── */

async function fetchDrafts(): Promise<DraftRow[]> {
  return api.get<DraftRow[]>("/agents/drafts");
}

const getAgentDrafts = query(fetchDrafts, "agents:drafts");

function refreshDrafts(): void {
  revalidate(getAgentDrafts.key);
}

export function useAgentDrafts(): Accessor<DraftRow[]> {
  return createMemo(() => getAgentDrafts());
}

/** Publish what Talos drafted; it replaces a stored agent of the same name. */
export async function publishAgentDraft(
  name: string,
  digest: string,
): Promise<Agent> {
  const dto = await api.post<AgentOut>(
    `/agents/drafts/${encodeURIComponent(name)}/publish`,
    { digest },
  );
  refreshDrafts();
  refreshAll();
  return toAgent(dto);
}

export async function discardAgentDraft(name: string): Promise<void> {
  await api.del(`/agents/drafts/${encodeURIComponent(name)}`);
  refreshDrafts();
}

/* ── Errors ───────────────────────────────────────────────────────────────── */

/** The backend's message for a failure, verbatim; `fallback` covers a
 *  transport failure that produced none. */
export function agentErrorMessage(err: unknown, fallback: string): string {
  return isApiError(err) ? err.detail : fallback;
}

/** The input a 422 blamed, when it named one. */
export function agentErrorField(err: unknown): string | null {
  return isApiError(err) ? (err.field ?? null) : null;
}
