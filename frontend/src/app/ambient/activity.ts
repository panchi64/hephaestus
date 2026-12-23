import { ACTION_TONES, type StrikeTone } from "~/ui";
import type {
  ChatActivity,
  ChatOutcome,
  ChatSummary,
} from "~/features/chat/model";
import { railActivity } from "~/lib/runState";

export interface ActivityStrike {
  threadId: string;
  tone: StrikeTone;
}

type Snapshot = ReadonlyMap<
  string,
  { activity?: ChatActivity; lastOutcome?: ChatOutcome }
>;

const OUTCOME_TONE: Record<ChatOutcome, StrikeTone> = {
  done: "nominal",
  error: "alert",
  blocked: "alert",
  cancelled: "neutral",
};

/** The field's load: one per live top-level thread, two for one waiting on the
 *  operator. Threads an agent spawned are the aurora's, not the load's. */
export function activityLoad(rows: readonly ChatSummary[]): number {
  let load = 0;
  for (const s of rows) {
    if (s.parentId) continue;
    if (s.activity === "awaiting_input") load += 2;
    else if (s.activity) load += 1;
  }
  return load;
}

/** The open thread as its own stream reports it, which the thread list can lag. */
export interface OpenThread {
  id: string | null;
  busy: boolean;
  awaiting: boolean;
}

/** The station bar's counts, over the same top-level threads the rail lists, so a locked
 *  private thread is in neither. `waiting` is ordered longest wait first. */
export function stationActivity(
  rows: readonly ChatSummary[],
  open: OpenThread,
): { running: number; waiting: string[] } {
  const waiting: ChatSummary[] = [];
  let running = 0;
  let openAnswered = false;
  for (const s of rows) {
    if (s.id === open.id && s.parentId) openAnswered = true;
    if (s.parentId) continue;
    const { activity } = railActivity(s);
    if (activity === "awaiting_input") waiting.push(s);
    else if (activity) running += 1;
    if (activity && s.id === open.id) openAnswered = true;
  }
  waiting.sort((a, b) => a.updatedAt.localeCompare(b.updatedAt));
  const ids = waiting.map((s) => s.id);
  if (!openAnswered && open.awaiting && open.id) ids.push(open.id);
  else if (!openAnswered && open.busy) running += 1;
  return { running, waiting: ids };
}

/** Live threads an agent spawned: sub-agents, and threads opened from inside another. */
export function liveSubagents(rows: readonly ChatSummary[]): number {
  return rows.filter((s) => s.parentId && s.activity).length;
}

/** The transitions between two reads of the thread list that strike lightning. Spawned
 *  threads never strike; they show as aurora. With no previous read there is nothing
 *  to compare, so the first list fires nothing. */
export function diffActivity(
  prev: Snapshot | undefined,
  rows: readonly ChatSummary[],
): { strikes: ActivityStrike[]; snapshot: Snapshot } {
  const snapshot = new Map(
    rows.map((s) => [
      s.id,
      { activity: s.activity, lastOutcome: s.lastOutcome },
    ]),
  );
  if (!prev) return { strikes: [], snapshot };
  const strikes: ActivityStrike[] = [];
  for (const s of rows) {
    if (s.parentId) continue;
    const was = prev.get(s.id)?.activity;
    const now = s.activity;
    if (now === was) continue;
    let tone: StrikeTone | undefined;
    if (now === "awaiting_input")
      tone = ACTION_TONES[s.awaitingKind ?? "approval"].status;
    else if (now && !was) tone = "info";
    else if (!now && was)
      tone = s.lastOutcome ? OUTCOME_TONE[s.lastOutcome] : "neutral";
    if (tone) strikes.push({ threadId: s.id, tone });
  }
  return { strikes, snapshot };
}
