/**
 * Operations on already-recorded turns (regenerate, edit, versions, rewind, compact,
 * delete, pin, snapshot keeper). Each is a thin relay to an endpoint that returns the new
 * active path, and the store is reseated from it.
 *
 * Reseat, don't patch: regenerate/edit optimistically reset the path before streaming,
 * the rest wait for the backend. None compute the resulting tree locally.
 *
 * Every op declines while a run is live, since a live fold would keep writing to a
 * replaced message. The controls are disabled on the same condition and nothing here
 * cancels a run; a run this client is not driving reaches the backend's 409.
 */

import type { Setter } from "solid-js";
import { api, isApiError } from "~/lib/api";
import { createInFlight } from "~/lib/inFlight";
import { effectiveSelection, type ModelSelection } from "~/lib/stores/models";
import { confirm, toast } from "~/ui";
import { toMessage } from "../data/messages";
import { toViewSnapshotRef } from "../data/viewSnapshots";
import type { ChatCreatedDTO, ConversationDetailDTO } from "../data/wire";
import { fetchRewindPreview, type RewindPreview } from "../data/rewind";
import { couldnt } from "../couldnt";
import type { ChatMessage, ContextUsage, ViewSnapshotRef } from "../model";
import {
  sendWithRestore,
  type RestoreChoice,
  type RestoreFiles,
} from "../rewindRestore";
import { threadToast } from "../whileShown";
import { nextId, reconcileTranscript } from "./patch";

/** Writes the transcript through a draft. Returning undefined keeps an updater from
 *  replacing the whole array by returning a value by accident. */
export type TranscriptSetter = (
  update: (draft: ChatMessage[]) => undefined,
) => void;

/** The store slots a conversation detail reseats — the active path, the window
 *  reading that moved with it, and the conversation-scoped snapshot history. */
export interface TranscriptStore {
  setMessages: TranscriptSetter;
  setUsage: Setter<ContextUsage | null>;
  setSnapshots: Setter<ViewSnapshotRef[]>;
}

/** Replace the transcript with the backend's active path, via the cold read's mapper. */
export function reseatFromDetail(
  store: TranscriptStore,
  detail: ConversationDetailDTO,
): void {
  store.setMessages(reconcileTranscript(detail.messages.map(toMessage)));
  store.setUsage(detail.context);
  store.setSnapshots((detail.snapshots ?? []).map(toViewSnapshotRef));
}

/** What the branching ops need from their controller. */
export interface BranchingContext extends TranscriptStore {
  messages: ChatMessage[];
  /** A getter, because `send` adopts a new thread's id mid-flight. */
  conversationId: () => string | null;
  /** Marks the open thread, returning whether the stream has stayed on it. */
  holdThread: () => () => boolean;
  /** The backend accepted work for a thread the operator has left since. */
  leftBehind: (conversationId: string) => void;
  /** Called before a request that starts a run, so Stop can wait for it; the returned call
   *  reports the run, or null when there is none. */
  announceStart: () => (runId: string | null) => void;
  sending: () => boolean;
  setSending: (value: boolean) => void;
  patchById: (id: string, fn: (m: ChatMessage) => void) => void;
  /** Per-instance model override (compare panes), or undefined to follow the picker. */
  overrideSelection: () => ModelSelection | null | undefined;
  driveRun: (runId: string, assistantId: string) => Promise<void>;
  reattachToLiveRun: (conversationId: string) => Promise<void>;
  /** Show the dry run of a file rewind and return the operator's choice. */
  askRestore: (
    conversationId: string,
    preview: RewindPreview,
    changed: boolean,
  ) => Promise<RestoreChoice>;
  onTurnComplete?: () => void;
}

export function createBranchingOps(ctx: BranchingContext) {
  const reseat = (detail: ConversationDetailDTO) =>
    reseatFromDetail(ctx, detail);

  /** Reseat only while the room is still on the thread the op targeted; the round trip
   *  is long enough for the operator to switch threads, and a late reseat would
   *  overwrite whichever thread is now on screen. */
  const reseatIfCurrent = (
    conversationId: string,
    detail: ConversationDetailDTO,
  ): void => {
    if (ctx.conversationId() === conversationId) reseat(detail);
  };

  /** Threads with a hand-started fold running. A fold holds a summarizer call (seconds
   *  on a local model) with nothing else visibly changing, so the room needs this to
   *  show it is working. Keyed by conversation because the controller outlives threads;
   *  `createInFlight` also owns the claim-before-first-await ordering. */
  const compacting = createInFlight<string>();

  /** A 409 means a turn this client is not driving (inbox-started, another tab); warn
   *  and attach to it. */
  function surfaceBusy(err: unknown): boolean {
    if (!isApiError(err) || err.status !== 409) return false;
    toast.warn("A turn is running in this thread. Stop it first.");
    ctx.setSending(false);
    const id = ctx.conversationId();
    if (id) void ctx.reattachToLiveRun(id);
    return true;
  }

  /** Set while a regenerate or edit is choosing about files, before `sending` is. */
  let offering = false;

  /** Post a regenerate or edit after offering to restore the turn's file changes;
   *  null when cancelled. `sending` is set only once the post starts, so a dialog does
   *  not lock the room. */
  async function postOffering(
    conversationId: string,
    messageId: string,
    onThread: () => boolean,
    post: (restore?: RestoreFiles) => Promise<ChatCreatedDTO>,
  ): Promise<ChatCreatedDTO | null> {
    offering = true;
    let started: ((runId: string | null) => void) | undefined;
    let runId: string | null = null;
    try {
      const outcome = await sendWithRestore({
        fetchPreview: () => fetchRewindPreview(conversationId, messageId),
        ask: (preview, changed) =>
          ctx.askRestore(conversationId, preview, changed),
        send: (restore) => {
          if (onThread()) {
            ctx.setSending(true);
            started ??= ctx.announceStart();
          }
          return post(restore);
        },
        isMissing: (err) => isApiError(err) && err.status === 404,
        confirmUnchecked: () =>
          confirm({
            title: "Couldn't check file changes",
            detail: "Files this turn changed may not be put back if you go on.",
            confirmLabel: "Continue without restoring",
          }),
      });
      if (outcome.sent) {
        runId = outcome.value.run_id;
        return outcome.value;
      }
      // A post refused as stale set `sending` before the operator was asked again.
      if (started && onThread()) ctx.setSending(false);
      return null;
    } finally {
      offering = false;
      started?.(runId);
    }
  }

  /** Re-answer an assistant turn (`messageId`) as a sibling version, using the current
   *  model selection. */
  async function regenerate(messageId: string): Promise<void> {
    const conversationId = ctx.conversationId();
    if (conversationId === null || ctx.sending() || offering) return;
    const i = ctx.messages.findIndex(
      (m) => m.id === messageId && m.role === "assistant",
    );
    if (i < 0) return;
    const override = ctx.overrideSelection();
    const sel = override ?? effectiveSelection();
    const onThread = ctx.holdThread();
    try {
      const created = await postOffering(
        conversationId,
        messageId,
        onThread,
        (restore) =>
          api.post<ChatCreatedDTO>("/chat/regenerate", {
            conversation_id: conversationId,
            message_id: messageId,
            endpoint_id: override?.endpointId,
            model: override?.model,
            restore_files: restore,
          }),
      );
      if (!created) return;
      if (!onThread()) return ctx.leftBehind(conversationId);
      const reset: ChatMessage = {
        id: messageId,
        role: "assistant",
        model: sel?.model,
        content: "",
        blocks: [],
        streaming: true,
        queued: true,
        createdAt: new Date().toISOString(),
      };
      ctx.setMessages(
        reconcileTranscript([...ctx.messages.slice(0, i), reset]),
      );
      await ctx.driveRun(created.run_id, messageId);
    } catch (err) {
      if (onThread() && surfaceBusy(err)) return;
      threadToast(conversationId).error(couldnt("regenerate the answer", err));
      if (onThread()) ctx.setSending(false);
    }
  }

  /** Re-ask an edited user turn (`messageId`) as a new version. Resolves once it is
   *  accepted, or with false when it wasn't (cancelled, refused or failed), so the caller
   *  keeps the draft. */
  async function edit(
    messageId: string,
    newText: string,
    selection?: ModelSelection | null,
    attachmentIds?: string[],
  ): Promise<boolean> {
    const conversationId = ctx.conversationId();
    const j = ctx.messages.findIndex(
      (m) => m.id === messageId && m.role === "user",
    );
    if (j < 0 || conversationId === null || ctx.sending() || offering)
      return false;
    const ids = attachmentIds ?? ctx.messages[j].attachmentIds ?? [];
    if (!newText.trim() && ids.length === 0) return false;
    const override = selection ?? ctx.overrideSelection();
    const sel = override ?? effectiveSelection();
    const prompt = newText.trim();
    const onThread = ctx.holdThread();
    try {
      const created = await postOffering(
        conversationId,
        messageId,
        onThread,
        (restore) =>
          api.post<ChatCreatedDTO>("/chat/edit", {
            conversation_id: conversationId,
            message_id: messageId,
            prompt,
            endpoint_id: override?.endpointId,
            model: override?.model,
            attachment_ids: ids,
            restore_files: restore,
          }),
      );
      if (!created) return false;
      if (!onThread()) {
        ctx.leftBehind(conversationId);
        return true;
      }
      const editedUser: ChatMessage = {
        ...ctx.messages[j],
        content: prompt,
        attachmentIds: ids.length ? ids : undefined,
      };
      const assistantId = nextId("a");
      const assistantMsg: ChatMessage = {
        id: assistantId,
        role: "assistant",
        model: sel?.model,
        content: "",
        blocks: [],
        streaming: true,
        queued: true,
        createdAt: new Date().toISOString(),
      };
      ctx.setMessages(
        reconcileTranscript([
          ...ctx.messages.slice(0, j),
          editedUser,
          assistantMsg,
        ]),
      );
      // Not awaited: the edit is in, and its editor closes while the answer streams.
      void ctx.driveRun(created.run_id, assistantId).catch((err: unknown) => {
        threadToast(conversationId).error(couldnt("follow the reply", err));
        if (onThread()) ctx.setSending(false);
      });
      return true;
    } catch (err) {
      if (onThread() && surfaceBusy(err)) return false;
      threadToast(conversationId).error(couldnt("save the edit", err));
      if (onThread()) ctx.setSending(false);
      return false;
    }
  }

  /** Switch a turn to a sibling version and refresh the sidebar. */
  async function switchVersion(
    messageId: string,
    index: number,
  ): Promise<void> {
    const conversationId = ctx.conversationId();
    if (conversationId === null || ctx.sending()) return;
    try {
      const detail = await api.post<ConversationDetailDTO>(
        `/conversations/${conversationId}/messages/${messageId}/version`,
        { index },
      );
      // Unconditional: the rail refresh concerns the thread that answered.
      reseatIfCurrent(conversationId, detail);
      ctx.onTurnComplete?.();
    } catch (err) {
      threadToast(conversationId).error(couldnt("switch versions", err));
    }
  }

  /** Rewind the thread to end at a turn; the operator's next send branches. */
  async function rewind(messageId: string): Promise<void> {
    const conversationId = ctx.conversationId();
    if (conversationId === null || ctx.sending()) return;
    try {
      const detail = await api.post<ConversationDetailDTO>(
        `/conversations/${conversationId}/messages/${messageId}/rewind`,
        {},
      );
      reseatIfCurrent(conversationId, detail);
      ctx.onTurnComplete?.();
      // Unconditional, like the refresh: the rewind happened whichever thread is on screen.
      toast.success("Rewound. Your next message starts a new version");
    } catch (err) {
      threadToast(conversationId).error(couldnt("rewind the thread", err));
    }
  }

  /** Fold older turns into a summary now instead of at the automatic threshold.
   *  It drives a run, so `fold.ts` renders its frames whichever trigger fired. Nothing is
   *  reseated afterwards: `conversation.compacted` already carries the checkpoint.
   *  `focus` is what the operator asked the summary to keep. */
  async function compactNow(focus?: string): Promise<void> {
    const conversationId = ctx.conversationId();
    if (conversationId === null || ctx.sending()) return;
    // The claim is taken before the first await. Failure is reported inside the task so
    // `run` resolves; callers treat a fold as fire-and-forget.
    await compacting.run(conversationId, async () => {
      const onThread = ctx.holdThread();
      const started = ctx.announceStart();
      try {
        // A send during the fold queues instead of starting a turn.
        ctx.setSending(true);
        const fold = await api.post<ChatCreatedDTO>(
          `/conversations/${conversationId}/compact`,
          focus ? { focus } : {},
        );
        started(fold.run_id);
        if (!onThread()) return ctx.leftBehind(conversationId);
        // No anchor message: the compaction frames seat their own turn.
        await ctx.driveRun(fold.run_id, "");
      } catch (err) {
        started(null);
        if (onThread()) ctx.setSending(false);
        threadToast(conversationId).error(couldnt("compact this thread", err));
      }
    });
  }

  /** Delete a turn and everything after it, in the open thread unless another is named: the
   *  room can move on while the operator is asked. Resolves whether it is gone. */
  async function removeMessage(
    messageId: string,
    conversationId = ctx.conversationId(),
  ): Promise<boolean> {
    if (conversationId === null) return false;
    if (conversationId === ctx.conversationId() && ctx.sending()) return false;
    try {
      const detail = await api.del<ConversationDetailDTO>(
        `/conversations/${conversationId}/messages/${messageId}`,
      );
      reseatIfCurrent(conversationId, detail);
      ctx.onTurnComplete?.();
      return true;
    } catch (err) {
      threadToast(conversationId).error(couldnt("delete the message", err));
      return false;
    }
  }

  /** Pin/unpin a turn, optimistically; reverts if the POST fails. */
  async function toggleMessagePin(messageId: string): Promise<void> {
    const conversationId = ctx.conversationId();
    if (conversationId === null) return;
    const msg = ctx.messages.find((m) => m.id === messageId);
    if (!msg) return;
    const next = !msg.pinned;
    ctx.patchById(messageId, (m) => {
      m.pinned = next;
    });
    try {
      await api.post(
        `/conversations/${conversationId}/messages/${messageId}/pin`,
        { pinned: next },
      );
    } catch (err) {
      ctx.patchById(messageId, (m) => {
        m.pinned = !next;
      });
      threadToast(conversationId).error(
        couldnt(next ? "pin the message" : "unpin the message", err),
      );
    }
  }

  /** Flip a snapshot's keeper bookmark optimistically (replace the element with a
   *  copy, never mutate in place); reverts on failure. */
  async function toggleSnapshotKeeper(
    snapshotId: string,
    keeper: boolean,
  ): Promise<void> {
    const conversationId = ctx.conversationId();
    ctx.setSnapshots((prev) =>
      prev.map((s) => (s.snapshotId === snapshotId ? { ...s, keeper } : s)),
    );
    try {
      await api.post(`/views/snapshots/${snapshotId}/keeper`, { keeper });
    } catch (err) {
      ctx.setSnapshots((prev) =>
        prev.map((s) =>
          s.snapshotId === snapshotId ? { ...s, keeper: !keeper } : s,
        ),
      );
      threadToast(conversationId).error(
        couldnt(
          keeper ? "mark the version as a keeper" : "unmark the keeper",
          err,
        ),
      );
    }
  }

  return {
    regenerate,
    edit,
    switchVersion,
    rewind,
    compactNow,
    /** True while a hand-started fold is running against that conversation. */
    isCompacting: compacting.has,
    removeMessage,
    toggleMessagePin,
    toggleSnapshotKeeper,
  };
}
