import type { TextTone } from "~/ui";
import type { Subagent } from "./data";
import { markdownPreview } from "./markdownPreview";
import { taskLabel } from "./taskItems";

/** A sub-agent's status as the operator needs it told: a blocked one says who it waits
 *  on, since only the first two of these are theirs to act on. */
export type AgentState =
  "approval" | "question" | "parent" | Exclude<Subagent["status"], "blocked">;

/** An older backend names no one, and then the operator is the one to look. */
export const agentState = (
  who: Pick<Subagent, "status" | "waitingOn">,
): AgentState =>
  who.status === "blocked" ? (who.waitingOn ?? "approval") : who.status;

/** Whether it can't go on until the operator answers. */
export const asksOperator = (
  who: Pick<Subagent, "status" | "waitingOn">,
): boolean => {
  const state = agentState(who);
  return state === "approval" || state === "question";
};

/** How each state reads. No state is told by hue alone: each has its word beside it. */
const STATE: Record<
  AgentState,
  { word: string; glyph: string; tone: TextTone }
> = {
  approval: { word: "Needs your approval", glyph: "bg-warn", tone: "warn" },
  question: { word: "Has a question for you", glyph: "bg-info", tone: "info" },
  parent: { word: "Waiting", glyph: "border border-warn", tone: "dim" },
  running: { word: "Working", glyph: "bg-nominal heph-caret", tone: "default" },
  queued: { word: "Queued", glyph: "border border-text", tone: "dim" },
  done: { word: "Reported", glyph: "bg-text", tone: "dim" },
  failed: { word: "Failed", glyph: "bg-alert", tone: "alert" },
  cancelled: { word: "Stopped", glyph: "bg-mark", tone: "dim" },
  stopped: { word: "Stopped early", glyph: "bg-mark", tone: "dim" },
};

/** The word, the state square's classes and the text tone for a sub-agent. `parent` is
 *  what the agent that launched it is called. */
export function stateSpec(
  who: Pick<Subagent, "status" | "waitingOn">,
  parent?: string,
): { word: string; glyph: string; tone: TextTone } {
  const state = agentState(who);
  return state === "parent" && parent
    ? { ...STATE.parent, word: `Waiting for ${parent}` }
    : STATE[state];
}

/** Waiting on the operator first, then working, then whatever went wrong. Not
 *  chronological: ordering by start time puts the one blocked row wherever it falls. */
const RANK: Record<AgentState, number> = {
  approval: 0,
  question: 0,
  parent: 1,
  running: 2,
  queued: 3,
  failed: 4,
  stopped: 5,
  cancelled: 6,
  done: 7,
};

export function byUrgency(a: Subagent, b: Subagent): number {
  const rank = RANK[agentState(a)] - RANK[agentState(b)];
  return rank !== 0 ? rank : b.startedAt.localeCompare(a.startedAt);
}

/** Those the chat asks for, longest running first. `shownId` is the agent whose own view
 *  is on screen: that view draws its ask, and one ask is answered in one place. */
export function chatAsks(
  cards: Subagent[],
  shownId: string | null,
): Subagent[] {
  return cards
    .filter((card) => asksOperator(card) && card.id !== shownId)
    .sort((a, b) => a.startedAt.localeCompare(b.startedAt));
}

export interface Placed {
  subagent: Subagent;
  level: number;
}

/** Depth-first, each card directly beneath its parent. A card whose parent is not in
 *  the list (the viewed thread, or one filtered into the other roster) is top level. */
export function arrange(cards: Subagent[]): Placed[] {
  const owned = new Set(cards.map((c) => c.conversationId));
  const children = new Map<string, Subagent[]>();
  const top: Subagent[] = [];
  for (const card of cards) {
    const parent = card.parentConversationId;
    if (owned.has(parent) && parent !== card.conversationId) {
      const siblings = children.get(parent);
      if (siblings) siblings.push(card);
      else children.set(parent, [card]);
    } else top.push(card);
  }
  const placed: Placed[] = [];
  const seen = new Set<string>();
  const walk = (card: Subagent, level: number) => {
    if (seen.has(card.id)) return;
    seen.add(card.id);
    placed.push({ subagent: card, level });
    for (const child of children.get(card.conversationId) ?? [])
      walk(child, level + 1);
  };
  for (const card of top) walk(card, 0);
  // A parent cycle leaves cards unreached from `top`; they still get a row.
  for (const card of cards) walk(card, 0);
  return placed;
}

/** How full its context window is, 0–100. Null when nothing has measured it yet:
 *  an empty gauge would claim the sub-agent has done nothing. */
export function fullness(
  subagent: Pick<Subagent, "contextUsed" | "contextWindow">,
): number | null {
  const { contextUsed: used, contextWindow: window } = subagent;
  if (used === null || window === null || window <= 0) return null;
  return Math.min(100, Math.round((used / window) * 100));
}

/** Fixed thresholds rather than the operator's composer ones: a roster row is a
 *  glance, not a setting. */
export function gaugeTone(
  value: number,
): Extract<TextTone, "default" | "warn" | "alert"> {
  if (value >= 90) return "alert";
  return value >= 75 ? "warn" : "default";
}

/** Its latest answer while it runs, its report once done, and why for a failure. */
export function latestLine(
  subagent: Pick<Subagent, "status" | "summary" | "error">,
): string {
  if (subagent.status === "failed") return subagent.error ?? "failed";
  if (subagent.summary) return subagent.summary;
  if (subagent.status === "queued") return "waiting for a slot";
  return subagent.status === "running" || subagent.status === "blocked"
    ? "working…"
    : "reported nothing";
}

/** What it is on right now, for the row that launched it: its running task or latest words
 *  while it works, the first line of what it handed back after, and its task until either. */
export function nowLine(
  who: Pick<Subagent, "status" | "summary" | "error" | "task" | "tasks">,
): string {
  if (who.status === "failed" && who.error) return who.error;
  const running =
    who.status === "running"
      ? who.tasks.find((task) => task.status === "in_progress")
      : undefined;
  if (running) return taskLabel(running);
  return (who.summary && markdownPreview(who.summary)) || who.task;
}

export interface RosterCounts {
  /** Waiting on the operator. */
  asking: number;
  /** Waiting on the agent that launched them. */
  waiting: number;
  working: number;
  queued: number;
  failed: number;
  done: number;
}

export function rosterCounts(subagents: Subagent[]): RosterCounts {
  const counts: RosterCounts = {
    asking: 0,
    waiting: 0,
    working: 0,
    queued: 0,
    failed: 0,
    done: 0,
  };
  for (const s of subagents) {
    if (asksOperator(s)) counts.asking++;
    else if (s.status === "blocked") counts.waiting++;
    else if (s.status === "running") counts.working++;
    else if (s.status === "queued") counts.queued++;
    else if (s.status === "failed") counts.failed++;
    else counts.done++;
  }
  return counts;
}

/** `1 needs you`, `2 need you`. */
export const askingLabel = (asking: number): string =>
  `${asking} ${asking === 1 ? "needs" : "need"} you`;

/** `3 agents working · 1 needs you` for the thread's status line, or "" with none live.
 *  Queued agents and ones waiting on another agent count as working here: what matters at
 *  this distance is whether the thread is finished and whether the operator is needed. */
export function activityLabel(counts: RosterCounts): string {
  const busy = counts.working + counts.queued + counts.waiting;
  return [
    busy > 0 && `${busy} ${busy === 1 ? "agent" : "agents"} working`,
    counts.asking > 0 &&
      (busy > 0
        ? askingLabel(counts.asking)
        : `${counts.asking} ${counts.asking === 1 ? "agent needs" : "agents need"} you`),
  ]
    .filter(Boolean)
    .join(" · ");
}

/** `1 needs you · 1 waiting · 2 working · 1 queued · 1 failed`, zero terms dropped. With
 *  nothing live or failed it is the total that finished; with no sub-agents, empty. */
export function countLabel(counts: RosterCounts): string {
  const terms = [
    counts.asking > 0 && askingLabel(counts.asking),
    counts.waiting > 0 && `${counts.waiting} waiting`,
    counts.working > 0 && `${counts.working} working`,
    counts.queued > 0 && `${counts.queued} queued`,
    counts.failed > 0 && `${counts.failed} failed`,
  ].filter(Boolean);
  if (terms.length > 0) return terms.join(" · ");
  return counts.done > 0 ? `${counts.done} done` : "";
}
