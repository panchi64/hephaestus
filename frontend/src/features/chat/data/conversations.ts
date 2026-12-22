/**
 * One conversation: how it is read, and everything the operator can do to it that isn't a
 * turn.
 *
 * Renaming, retitling, forking, deleting, revoking a grant, forcing compaction on or off —
 * each is a thin relay to a live endpoint, and each ends by telling the list to re-read
 * itself rather than patching a second copy of the truth locally. That is the rule
 * this module exists to keep: the backend owns a conversation's state, and the client's
 * job is to ask again, not to guess what the answer became.
 */

import { createMemo, createSignal, type Accessor } from "solid-js";
import {
  ensureUnlocked,
  isPrivateLocked,
  withPrivateAccess,
} from "~/features/private";
import { api, isApiError } from "~/lib/api";
import type { TaskItem } from "~/lib/stream";
import {
  permissionLevel,
  type ApprovalGrant,
  type ChatSession,
  type CompactionState,
  type PlanDocument,
} from "../model";
import { dropDrafts, threadsWithDrafts } from "../threadDrafts";
import { toMessage } from "./messages";
import { deriveTitle, toActiveRun, toStats } from "./summaries";
import { toViewSnapshotRef } from "./viewSnapshots";
import { refreshSessions } from "./sessions";
import { revealTitle } from "./titleReveals";
import type {
  ApprovalGrantDTO,
  ConversationDetailDTO,
  ConversationSummaryDTO,
} from "./wire";

/** A thread as the backend has it. */
export const readConversation = (id: string): Promise<ConversationDetailDTO> =>
  api.get<ConversationDetailDTO>(`/conversations/${id}`);

async function fetchSession(id: string): Promise<ChatSession> {
  const dto = await withPrivateAccess(() => readConversation(id));
  return {
    id: dto.id,
    title: deriveTitle(dto),
    untitled: dto.title === null,
    private: dto.private ?? false,
    messages: dto.messages.map(toMessage),
    context: dto.context,
    stats: dto.stats ? toStats(dto.stats) : null,
    activeRun: toActiveRun(dto.active_run),
    snapshots: (dto.snapshots ?? []).map(toViewSnapshotRef),
    permission: permissionLevel(dto.permission_level ?? undefined),
    effort: dto.effort ?? "",
  };
}

/** Loads a session. A null id means a new, unsaved conversation — nothing is fetched
 *  and the read is `undefined`, so the screen renders an empty thread.
 *
 *  `revision` re-reads the same thread when it changes. The main room does not need it —
 *  its transcript is fed by the run stream, and a re-read there would fight the stream —
 *  but a thread nobody is streaming has no other way to move: a sub-agent's transcript is
 *  read from outside its own run, and the panel's poll is what knows it has got further. */
export function useChatSession(
  id: Accessor<string | null>,
  revision: Accessor<unknown> = () => null,
): Accessor<ChatSession | undefined> {
  return createMemo(() => {
    const value = id();
    revision();
    return value === null ? undefined : fetchSession(value);
  });
}

export async function renameConversation(
  id: string,
  title: string,
): Promise<void> {
  await api.patch(`/conversations/${id}`, { title });
  refreshSessions();
}

/** Re-derive a thread's title on demand. The backend names it from every question
 *  the operator asked across the thread (not just the opening line, and never the
 *  assistant's replies), then this reveals the result with the same typewriter
 *  animation as the first-turn auto-title so both surfaces stay in lockstep. */
export async function regenerateTitle(id: string): Promise<void> {
  // Titling resolves the backend `utility`→`main` binding (with its pinned model),
  // the same source every background caller uses — no per-request override needed.
  const summary = await api.post<ConversationSummaryDTO>(
    `/conversations/${id}/retitle`,
    {},
  );
  if (summary.title) revealTitle(id, summary.title);
  refreshSessions();
}

/** Reveal an auto-title still being written when its run ended. The backend holds the
 *  request until that title lands or gives up, so this resolves once either way. */
export async function collectLateTitle(id: string): Promise<void> {
  const { title } = await api.get<{ title: string | null }>(
    `/conversations/${id}/title`,
  );
  if (title) revealTitle(id, title);
  refreshSessions();
}

/** File a thread's whole spawn family in or out of the Private area,
 *  opening the area first (or choosing a first PIN). False if the operator backed out. */
export async function setConversationPrivate(
  id: string,
  value: boolean,
): Promise<boolean> {
  if (!(await ensureUnlocked())) return false;
  await api.put(`/conversations/${id}/private`, { private: value });
  refreshSessions();
  return true;
}

export async function deleteConversation(id: string): Promise<void> {
  await api.del(`/conversations/${id}`);
  dropDrafts(id);
  refreshSessions();
}

/** Drop the drafts of threads deleted some other way: with their parent, all at once, or
 *  from another window. Each is asked about, since a thread can be missing from the list
 *  because of its project or the lock. No answer keeps its text.
 *
 *  @param listed Threads known to be there. */
export async function dropGoneDrafts(
  listed: ReadonlySet<string> = new Set(),
): Promise<void> {
  await Promise.all(
    threadsWithDrafts()
      .filter((id) => !listed.has(id))
      .map(async (id) => {
        try {
          await fetchTasks(id);
        } catch (err) {
          if (isApiError(err) && err.status === 404) dropDrafts(id);
        }
      }),
  );
}

/** Copy a thread's history up to `messageId` into a new conversation and return
 *  its id. The backend returns the *fork's* detail, so the caller navigates in one
 *  round-trip; the source thread is untouched. */
export async function forkConversation(
  conversationId: string,
  messageId: string,
): Promise<string> {
  const detail = await api.post<ConversationDetailDTO>(
    `/conversations/${conversationId}/messages/${messageId}/fork`,
    {},
  );
  refreshSessions();
  return detail.id;
}

// Bumped when an approval is submitted that records a conversation grant, so the
// AUTO-APPROVED strip refetches at approve time rather than waiting for the next
// stream-state toggle (the run is already mid-flight when the grant is made).
const [grantsRevision, setGrantsRevision] = createSignal(0);
export const conversationGrantsRevision = grantsRevision;

/** Tell the AUTO-APPROVED strip a grant was just recorded, so it refetches now
 *  rather than at the next stream-state toggle. */
export function bumpGrantsRevision(): void {
  setGrantsRevision((n) => n + 1);
}

/** The tools the operator allowed to auto-approve for the rest of this conversation. */
export async function fetchGrants(
  conversationId: string,
): Promise<ApprovalGrant[]> {
  const rows = await api.get<ApprovalGrantDTO[]>(
    `/conversations/${conversationId}/grants`,
  );
  return rows.map((r) => ({ toolName: r.tool_name }));
}

/** The agent's task list for a thread.
 *
 *  The list also arrives live on `tasks.updated`, but a client opening or reloading a
 *  conversation has no stream to replay — this is how the panel starts from the truth
 *  instead of staying empty until the next mutation.
 */
export async function fetchTasks(conversationId: string): Promise<TaskItem[]> {
  return api.get<TaskItem[]>(`/conversations/${conversationId}/tasks`);
}

/** Whether the backend refuses a thread because the Private area is locked, without asking
 *  for the PIN. False when there is no answer. It reads the task list, which is small and
 *  refused like everything else a private thread has. */
export async function isRefusedByLock(
  conversationId: string,
): Promise<boolean> {
  try {
    await fetchTasks(conversationId);
    return false;
  } catch (err) {
    return isPrivateLocked(err);
  }
}

/** Whether a thread is in the Private area, without asking for the PIN; undefined when
 *  there is no answer. It reads the thread itself, which says so either way: anything less
 *  is served for a private thread too while another window has the area open. */
export async function fetchIsPrivate(id: string): Promise<boolean | undefined> {
  try {
    const dto = await readConversation(id);
    return dto.private ?? false;
  } catch (err) {
    return isPrivateLocked(err) || undefined;
  }
}

/** The written plan a thread is working to, or null where it has none.
 *
 *  The backfill half of `plan.updated`, for the same reason as the list above — and
 *  `null` rather than a 404, because having no plan is the ordinary state of nearly
 *  every thread rather than a miss.
 */
export async function fetchPlan(
  conversationId: string,
): Promise<PlanDocument | null> {
  return api.get<PlanDocument | null>(`/conversations/${conversationId}/plan`);
}

/** Revoke one conversation auto-approval — the next call it covered asks again. */
export async function revokeGrant(
  conversationId: string,
  toolName: string,
): Promise<void> {
  await api.del(
    `/conversations/${conversationId}/grants/${encodeURIComponent(toolName)}`,
  );
}

/** This conversation's compaction state (its override + the resolved effective on/off) —
 *  folding older turns into a summary once the context window fills. The only reduction
 *  there is; per-tool-result digesting was removed. */
export async function fetchAutoCompactOverride(
  conversationId: string,
): Promise<CompactionState> {
  return api.get<CompactionState>(
    `/conversations/${conversationId}/auto-compact`,
  );
}

/** Force conversation compaction on/off for this chat (or `null` to inherit the global
 *  setting); returns the new state. */
export async function setAutoCompactOverride(
  conversationId: string,
  override: boolean | null,
): Promise<CompactionState> {
  return api.put<CompactionState>(
    `/conversations/${conversationId}/auto-compact`,
    { override },
  );
}
