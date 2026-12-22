/**
 * A thread's sub-agents: the cards, and the transcript behind one.
 *
 * Only the list is this feature's own. A sub-agent is a conversation, so its transcript
 * uses the main room's message fetch, and its live tail, approval and cancel are run routes.
 *
 * A failed read is not a thread with no sub-agents, hence the `ok` flag. Read as "none"
 * it would empty a panel of working sub-agents and stop the poll that would correct it,
 * since nothing left in the list is live.
 */

import { api, isApiError } from "~/lib/api";
import type { TaskItem } from "~/lib/stream/events";
import type { BranchState } from "./branch";

/** One sub-agent, as the panel shows it. */
export interface Subagent {
  id: string;
  /** Where the transcript is read from. */
  conversationId: string;
  /** For the live tail, the approval, and cancelling. */
  runId: string;
  /** The name the launching agent gave this sub-agent (`helper-function-finder`, not
   *  `explorer`). The model addresses it by this, and it tells identical cards apart. */
  handle: string;
  /** Its designation (`BRAX-07`); empty for a row written before callsigns. */
  callsign: string;
  /** Its class's display name (`Tripodes`); empty for the same old rows. */
  agentClass: string;
  /** Which sub-agent off the roster this is — built-in or project-declared. */
  name: string;
  task: string;
  /** Its own task list. Rides the list read, which is already polled while anything is
   *  live, instead of a poll per sub-agent. */
  tasks: TaskItem[];
  status: SubagentStatus;
  /** Who a `blocked` one waits on; null for every other status. */
  waitingOn: SubagentWait | null;
  /** Its report once it has one; while it runs, its latest answer. Prose only: the
   *  backend strips any machine-readable block. */
  summary: string | null;
  /** That block as data, when the agent wrote one. */
  findings: ReportFindings | null;
  /** The reports `summary` replaced, newest first. */
  earlierReports: string[];
  error: string | null;
  /** The branch of its own worktree, and what the agent that launched it did with it.
   *  Both null for one that worked in the launcher's files. */
  branch: string | null;
  branchState: "open" | "merged" | "discarded" | null;
  contextUsed: number | null;
  contextWindow: number | null;
  /** `<endpoint>/<model>` it runs on, and what chose it; empty on older rows. */
  model: string;
  modelSource: SubagentModelSource | "";
  startedAt: string;
  endedAt: string | null;
  /** The thread this agent was spawned from: the viewed conversation, or another
   *  card's `conversationId`. */
  parentConversationId: string;
  /** 1 for an agent spawned directly by the tree's root thread. */
  depth: number;
  /** Whether the operator has opened it as a thread of its own. */
  opened: boolean;
}

/** On the operator, for an approval or an answer, or on the agent that launched it. */
export type SubagentWait = "approval" | "question" | "parent";

export interface ReportSource {
  url?: string | null;
  ref?: string | null;
  title?: string | null;
}

/** A report as data. Any list may be empty. */
export interface ReportFindings {
  findings: {
    statement: string;
    confidence: "high" | "medium" | "low";
    sources: ReportSource[];
    topic?: string | null;
  }[];
  conflicts: {
    question: string;
    positions: { claim: string; sources: ReportSource[] }[];
    assessment?: string | null;
  }[];
  coverage: {
    topic: string;
    depth: "none" | "thin" | "adequate" | "deep";
    source_count: number;
    gaps: string[];
  }[];
  unresolved: string[];
}

/** `queued` waits for a free slot, `blocked` for an answer (`waitingOn`). `stopped` is
 *  partial work, cut off by a time or turn limit or a restart, that its parent may
 *  continue. */
export type SubagentStatus =
  | "running"
  | "queued"
  | "blocked"
  | "done"
  | "failed"
  | "cancelled"
  | "stopped";

/** `pin` is the operator's model on the agent; `spawn`, one the launching agent picked
 *  from the operator's list; `role`, the sub-agent model; `parent`, the launcher's own. */
export type SubagentModelSource = "pin" | "spawn" | "role" | "parent";

const MODEL_SOURCE_LABEL: Record<SubagentModelSource, string> = {
  pin: "pinned",
  spawn: "chosen at launch",
  role: "sub-agent model",
  parent: "parent's model",
};

/** `local/qwen3 · pinned`, or "" for a row written before models were recorded. */
export function modelText(who: {
  model: string;
  modelSource: SubagentModelSource | "";
}): string {
  if (!who.model) return "";
  return who.modelSource
    ? `${who.model} · ${MODEL_SOURCE_LABEL[who.modelSource]}`
    : who.model;
}

/** `BRAX · auth-helper-finder`: what every surface calls a sub-agent. The job name alone
 *  for a row written before callsigns. */
export const subagentName = (who: {
  callsign?: string;
  handle: string;
}): string => (who.callsign ? `${who.callsign} · ${who.handle}` : who.handle);

/** The short form, where the full name was just said: its callsign, or its job name. */
export const subagentShortName = (who: {
  callsign?: string;
  handle: string;
}): string => who.callsign || who.handle;

/** Still expected to report. */
export function isLive(subagent: Subagent): boolean {
  return (
    subagent.status === "running" ||
    subagent.status === "queued" ||
    subagent.status === "blocked"
  );
}

interface SubagentDTO {
  id: string;
  conversation_id: string;
  run_id: string;
  handle: string;
  callsign: string;
  agent_class: string;
  name: string;
  task: string;
  tasks: TaskItem[];
  status: SubagentStatus;
  waiting_on?: SubagentWait | null;
  summary: string | null;
  findings?: ReportFindings | null;
  earlier_reports?: string[];
  error: string | null;
  context_used: number | null;
  context_window: number | null;
  model?: string;
  model_source?: SubagentModelSource | "";
  branch?: string | null;
  branch_state?: Subagent["branchState"];
  started_at: string;
  ended_at: string | null;
  parent_conversation_id: string;
  depth: number;
  opened: boolean;
}

function toSubagent(dto: SubagentDTO): Subagent {
  return {
    id: dto.id,
    conversationId: dto.conversation_id,
    runId: dto.run_id,
    // Rows written before handles existed fall back to the spec name.
    handle: dto.handle || dto.name,
    callsign: dto.callsign ?? "",
    agentClass: dto.agent_class ?? "",
    name: dto.name,
    task: dto.task,
    tasks: dto.tasks ?? [],
    status: dto.status,
    waitingOn: dto.waiting_on ?? null,
    summary: dto.summary,
    findings: dto.findings ?? null,
    earlierReports: dto.earlier_reports ?? [],
    error: dto.error,
    branch: dto.branch ?? null,
    branchState: dto.branch_state ?? null,
    contextUsed: dto.context_used,
    contextWindow: dto.context_window,
    model: dto.model ?? "",
    modelSource: dto.model_source ?? "",
    startedAt: dto.started_at,
    endedAt: dto.ended_at,
    parentConversationId: dto.parent_conversation_id,
    depth: dto.depth,
    opened: dto.opened,
  };
}

/** `ok` is false when the list could not be read, which differs from an empty list. */
export interface SubagentsRead {
  subagents: Subagent[];
  /** The newest run on the viewed thread itself, live or ended: a report wakes it with no
   *  event a room that isn't already streaming would hear. */
  latestRunId: string | null;
  ok: boolean;
}

/** Every agent below this thread at any depth, newest first. */
export async function fetchSubagents(
  conversationId: string,
): Promise<SubagentsRead> {
  try {
    const res = await api.get<{
      subagents: SubagentDTO[];
      latest_run_id?: string | null;
    }>(`/conversations/${conversationId}/subagents`);
    return {
      subagents: res.subagents.map(toSubagent),
      latestRunId: res.latest_run_id ?? null,
      ok: true,
    };
  } catch (err) {
    console.warn("sub-agents unavailable", err);
    return { subagents: [], latestRunId: null, ok: false };
  }
}

/** What a sub-agent's own thread calls it: its callsign, or its handle for rows written
 *  before callsigns. Read from the parent's roster, the only place it is kept. */
export async function fetchOwnCallsign(
  conversationId: string,
  parentId: string,
): Promise<string | undefined> {
  const read = await fetchSubagents(parentId);
  const own = read.subagents.find((s) => s.conversationId === conversationId);
  return own ? own.callsign || own.handle : undefined;
}

/** What waits on a sub-agent's branch, its uncommitted work included. */
export type AgentChanges = Pick<
  BranchState,
  "branch" | "filesChanged" | "insertions" | "deletions" | "patch" | "files"
>;

/** Null once its launcher has merged or discarded it. */
export async function fetchAgentChanges(
  conversationId: string,
): Promise<AgentChanges | null> {
  try {
    return await api.get<AgentChanges>(
      `/conversations/${conversationId}/agent/changes`,
    );
  } catch (err) {
    if (isApiError(err) && err.status === 404) return null;
    throw err;
  }
}

/** Stop every live agent below a thread that has no run of its own. Their reports go
 *  to the held inbox, so nothing wakes the thread. Rejects with a 409 when the thread
 *  has a run: that run's cancel stops its agents. */
export async function stopThreadAgents(
  conversationId: string,
): Promise<string[]> {
  const res = await api.post<{ stopped: string[] }>(
    `/conversations/${conversationId}/agents/stop`,
    {},
  );
  return res.stopped;
}

/** Stop one agent and everything below it, by its own thread: one waiting on its agents
 *  has no run to cancel. Resolves false when the backend refused it. */
export async function stopSubagent(conversationId: string): Promise<boolean> {
  try {
    await api.post(`/conversations/${conversationId}/agent/stop`, {});
    return true;
  } catch (err) {
    console.warn("sub-agent could not be stopped", err);
    return false;
  }
}

/** Open an agent's conversation as a thread of its own; the id to navigate to, or null
 *  when the backend refused it. */
export async function openSubagentThread(
  conversationId: string,
): Promise<string | null> {
  try {
    const res = await api.post<{ id: string; parent_id: string }>(
      `/conversations/${conversationId}/open`,
      {},
    );
    return res.id;
  } catch (err) {
    console.warn("sub-agent could not be opened as a thread", err);
    return null;
  }
}
