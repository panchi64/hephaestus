/**
 * The thread controller: one conversation's live signals and the ops that start and stop turns.
 * The store is authoritative for the live thread, the backend for what a turn was; a mid-stream
 * refetch lacks the reply, so `binding.ts` never re-seeds a live thread.
 * Teardown and reconcile can call each other, so two wirings reach the drive at call time.
 */

import { createEffect, createSignal, onFlush, untrack } from "solid-js";
import { toSpan } from "~/features/observability/data";
import { recordLiveSpan } from "~/features/observability/live";
import { liveRunIdOf } from "./liveRun";
import { withPrivateAccess } from "~/features/private";
import { api } from "~/lib/api";
import {
  effectiveSelection,
  refreshRoles,
  setSelectedModel,
  type ModelSelection,
} from "~/lib/stores/models";
import type { StagedFolder } from "~/lib/stores/stagedFolders";
import type { PluginWindowOpened, TaskItem } from "~/lib/stream";
import { toast } from "~/ui";
import type { PlanDocument } from "../model";
import { threadToast } from "../whileShown";
import { CONTINUE_PROMPT } from "../data/constants";
import { collectLateTitle, readConversation } from "../data/conversations";
import { refreshSessions } from "../data/sessions";
import type { ChatSendDTO, ConversationDetailDTO } from "../data/wire";
import type {
  ActiveRun,
  ChatMessage,
  ContextUsage,
  ConversationStats,
  PermissionLevel,
  ViewSnapshotRef,
} from "../model";
import { createApprovalOps } from "./approvals";
import { createThreadBinding } from "./binding";
import { toMessage } from "../data/messages";
import {
  createBranchingOps,
  reseatFromDetail,
  type TranscriptStore,
} from "./branching";
import { askRestore } from "../askRestore";
import { couldnt } from "../couldnt";
import { carryFailure } from "../runFailure";
import { adoptLiveIdentity } from "./reseatIdentity";
import { attachOptions, createRunDrive } from "./drive";
import {
  createFolder,
  type FoldState,
  type RunClock,
  type RunQueue,
} from "./fold";
import {
  createPatchById,
  createTranscript,
  nextId,
  reconcileTranscript,
} from "./patch";
import { createResumeOps } from "./resume";
import { createSteeringOps } from "./steering";
import { markStopped } from "./stopped";
import { deliveryDue } from "../inbox";

export interface ChatStreamOptions {
  /** Which new thread a null `key()` stands for. A change while the key stays null is a
   *  switch to another new thread. */
  visit?: () => unknown;
  /** Fired once when a brand-new conversation receives its backend id. */
  onConversationStarted?: (id: string) => void;
  /** Fired once the backend took a send, as a turn or into the queue. */
  onSendAccepted?: () => void;
  /** Fired with the text of a queued-message edit that came too late, once the operator has
   *  left its thread. Unset, the text goes to `undeliveredDraft`. */
  onEditReturned?: (conversationId: string, text: string) => void;
  /** Fired when a turn finishes, done or errored. */
  onTurnComplete?: () => void;
  /** Fired when the backend refuses the thread's run because the Private area is locked. */
  onRefusedByLock?: (conversationId: string) => Promise<void>;
  /** Per-instance model override instead of the global picker (compare panes). */
  selection?: () => ModelSelection | null;
  /** Mark a new conversation as scratch, hidden from the sidebar (compare panes). */
  ephemeral?: boolean;
  /** Project for the next new conversation; read only on the send that creates it. */
  projectId?: () => string | undefined;
  /** Folders the new conversation is given; read only on the creating send. */
  folders?: () => readonly StagedFolder[];
  /** Files the new conversation in the Private area; read only on the creating send. */
  private?: () => boolean;
  /** Sent on every send: the backend persists the latest level named. */
  permission?: () => PermissionLevel;
  /** "" clears the thread's effort to the endpoint's; undefined leaves it. */
  effort?: () => string | undefined;
  /** The custom agent to name; undefined leaves the thread's as it is. */
  agent?: (isNewThread: boolean) => string | undefined;
  /** Fired once a send that named an agent was accepted. */
  onAgentSent?: (name: string) => void;
  /** Fired when the run moved the level. A caller that sends a level must handle it or the
   *  next send overwrites the change. */
  onPermissionChanged?: (level: PermissionLevel) => void;
  onBrowserOpened?: () => void;
  onPluginWindowOpened?: (window: PluginWindowOpened) => void;
  initialContext?: () => ContextUsage | null | undefined;
  initialStats?: () => ConversationStats | null | undefined;
  activeRun?: () => ActiveRun | null | undefined;
  /** A reattached run on an untitled thread may be the first turn, whose auto-title can
   *  land after the run ends. */
  untitled?: () => boolean | undefined;
  initialSnapshots?: () => ViewSnapshotRef[] | undefined;
}

export function createChatStream(
  initial: () => ChatMessage[] | undefined,
  key: () => string | null = () => null,
  options: ChatStreamOptions = {},
) {
  const { messages, setMessages, setMessagesUnflushed, inOneWrite } =
    createTranscript();
  const [snapshots, setSnapshots] = createSignal<ViewSnapshotRef[]>([]);
  const [sending, setSendingSignal] = createSignal(false);
  // Picked up rather than sent. Written in the same frame as `sending`, so an edge reader
  // sees both.
  const [resumed, setResumed] = createSignal(false);
  const setSending = (value: boolean, resumedRun = false): void => {
    setResumed(value && resumedRun);
    setSendingSignal(value);
  };
  // The last run ended in `run.error`.
  const [errored, setErrored] = createSignal(false);
  // Drives the title throbber until `conversation.titled` or `awaitLateTitle` settles.
  const [titlePending, setTitlePending] = createSignal(false);
  const [usage, setUsage] = createSignal<ContextUsage | null>(null);
  const [stats, setStats] = createSignal<ConversationStats | null>(null);
  // `tasks.updated` carries the whole list: replace, never merge.
  const [tasks, setTasks] = createSignal<TaskItem[]>([]);
  const [plan, setPlan] = createSignal<PlanDocument | null>(null);
  const [runClock, setRunClock] = createSignal<RunClock | null>(null);
  const [runQueue, setRunQueue] = createSignal<RunQueue | null>(null);
  // Shared by reference: the fold advances it and the drive resets it.
  const foldState: FoldState = {
    maxFoldedSeq: 0,
    foldTarget: null,
    tasksRevision: 0,
    planRevision: 0,
    activeRunId: null,
    runKind: null,
    epoch: 0,
    replayThrough: 0,
  };
  // Makes the cold-read reattach effect fire at most once per run.
  let reattachedRunId: string | null = null;
  // Held twice: a `let` for reads mid-callback (a signal read would subscribe the effect), and
  // a signal so a new thread's id renders before `key()` catches up.
  let activeConversationId: string | null = null;
  const [boundConversationId, setBoundConversationId] = createSignal<
    string | null
  >(null);
  /** All writes to `activeConversationId` go through here, or the signal goes stale. */
  const bindConversation = (id: string | null): void => {
    activeConversationId = id;
    setBoundConversationId(id);
  };

  let bindings = 0;
  /** Marks the open thread, returning whether the stream has stayed on it. Not an id check:
   *  a new thread has no id, and leaving a thread drops its drive even if it is reopened. */
  const holdThread = (): (() => boolean) => {
    const at = bindings;
    return () => bindings === at;
  };
  /** The backend accepted work for a thread left meanwhile. Its run is found when the thread
   *  is reopened, or here if it already has been. */
  const leftBehind = (id: string): void => {
    if (!options.ephemeral) refreshSessions();
    if (activeConversationId !== id) return;
    void steering.refresh();
    void catchUp();
  };

  // From the press of Stop until the turn has let go.
  const [stopping, setStopping] = createSignal(false);
  let cancelling: { onThread: () => boolean; done: Promise<void> } | null =
    null;
  // A turn asked for and not yet answered, whose run Stop has to wait for.
  let starting: {
    onThread: () => boolean;
    run: Promise<string | null>;
  } | null = null;
  /** Announce a turn before asking the backend for it. The returned call reports its run, or
   *  null when there is none; only the first report counts. */
  const announceStart = (): ((runId: string | null) => void) => {
    const { promise, resolve } = Promise.withResolvers<string | null>();
    const mine = { onThread: holdThread(), run: promise };
    starting = mine;
    return (runId) => {
      if (starting === mine) starting = null;
      resolve(runId);
    };
  };

  const store: TranscriptStore = { setMessages, setUsage, setSnapshots };
  const reseat = (detail: ConversationDetailDTO) =>
    reseatFromDetail(store, detail);
  // Adopting the backend's ids first makes reconcile update the turn, not remount it.
  const reseatMessages = (detail: ConversationDetailDTO) => {
    const next = detail.messages.map(toMessage);
    carryFailure(messages, next);
    const renames = adoptLiveIdentity(messages, next);
    if (renames.length)
      setMessages((m) => {
        for (const [i, id] of renames) m[i].id = id;
      });
    setMessages(reconcileTranscript(next));
  };

  const patchById = createPatchById(setMessages);

  // Declared before the fold, which keeps the inbox current from `message.*` events.
  const steering = createSteeringOps({
    conversationId: () => activeConversationId,
    // Reached at call time: declared below.
    afterRelease: (due) => void followQueued(due),
    onEditReturned: options.onEditReturned,
  });

  const foldEvent = createFolder({
    state: foldState,
    patchById,
    setMessages,
    inbox: { get: steering.currentInbox, set: steering.setInbox },
    setSnapshots,
    setTasks,
    setPlan,
    // See `FoldDeps.setPermission`; a no-op for callers with no level (compare pane).
    setPermission: (level) => options.onPermissionChanged?.(level),
    setUsage,
    setStats,
    setErrored,
    setTitlePending,
    setRunClock,
    setRunQueue,
    // A checkpoint names a turn this transcript lacks, so the persisted thread wins.
    // Reached at call time: the resume ops are built below.
    onFoldMisplaced: () => void resume.reconcileStaleDecision(),
    onBrowserOpened: options.onBrowserOpened,
    onSettingsChanged: refreshRoles,
    onSpan: (runId, span) => recordLiveSpan(runId, toSpan(span)),
    onPluginWindowOpened: options.onPluginWindowOpened,
  });

  // Messages queued with no live run emit no events, so read on every thread change.
  createEffect(boundConversationId, (id) => {
    steering.reset();
    if (id !== null) void steering.refresh();
  });

  // Reconciles the optimistic store with persisted rows. Reaches the drive at call time:
  // reconciling can discover a live run and hand it back to be driven.
  const resume = createResumeOps({
    conversationId: () => activeConversationId,
    fetchDetail: readConversation,
    messages,
    reseat,
    reseatMessages,
    reattachRun: (runId, opts) => drive.reattachRun(runId, opts),
  });

  const drive = createRunDrive({
    messages,
    setMessages,
    patchById,
    inOneWrite,
    state: foldState,
    foldEvent,
    setSending,
    setErrored,
    titlePending,
    setTitlePending,
    collectTitle: collectLateTitle,
    deliveryDue: () => deliveryDue(steering.currentInbox()),
    followQueued: (due) => followQueued(due),
    conversationId: () => activeConversationId,
    reseatAfterRun: resume.reseatAfterRun,
    recoverLostRun: resume.recoverLostRun,
    refetchRun: resume.refetchRun,
    onConversationStarted: (id) => options.onConversationStarted?.(id),
    onTurnComplete: () => options.onTurnComplete?.(),
    onRefusedByLock: async () => {
      if (activeConversationId !== null)
        await options.onRefusedByLock?.(activeConversationId);
    },
  });

  const approvals = createApprovalOps({
    messages,
    patchById,
    sending,
    activeRunId: () => foldState.activeRunId,
    reconcileStaleDecision: () => resume.reconcileStaleDecision(),
  });

  // Never re-seeds over a live conversation.
  createThreadBinding({
    key,
    visit: options.visit,
    initial,
    messages,
    boundTo: () => activeConversationId,
    onBind: (id) => {
      bindings++;
      // Returning to a still-streaming thread must let the cold-reattach effect fire
      // again for the same run id.
      reattachedRunId = null;
      bindConversation(id);
      // A switch supersedes the drive that would clear these (`drive.ts` skips teardown
      // for a superseded run), so reset them here.
      setTitlePending(false);
      setRunClock(null);
      setRunQueue(null);
      setStopping(false);
    },
    supersede: drive.supersede,
    setSending,
    state: foldState,
    // The binding writes from an effect callback, where a flush is not allowed.
    setMessages: setMessagesUnflushed,
    setUsage,
    setStats,
    setSnapshots,
    setTasks,
    setPlan,
    initialContext: options.initialContext,
    initialStats: options.initialStats,
    initialSnapshots: options.initialSnapshots,
  });

  /** Start a turn, or queue into the live run. Resolves false once known refused, so the
   *  composer restores the text; true once an accepted turn's run has ended. */
  async function send(
    text: string,
    attachmentIds: string[] = [],
    extras: {
      /** The stopped turn's branch node id, whose stop marker the backend retires. */
      continuesMessageId?: string;
      /** The slash command `text` started from; the backend expands it. */
      command?: { name: string; argument: string } | null;
      /** Workspace-relative paths named with `@`, sent as references only. */
      fileRefs?: string[];
      /** The chat model to switch to first; the message isn't sent if that fails. */
      model?: ModelSelection | null;
      /** Called with the queued message's id when the thread was busy. */
      onQueued?: (messageId: string) => void;
    } = {},
  ): Promise<boolean> {
    const { continuesMessageId, command, fileRefs, model } = extras;
    if (!text.trim() && attachmentIds.length === 0) return false;
    // A send during a turn is queued and shows in the inbox, with no optimistic row.
    const live = sending();
    if (live && activeConversationId === null) {
      // No thread to queue against yet, so the caller puts the message back.
      toast.info("The thread is still being created. Send again in a moment.");
      return false;
    }

    const wasNew = activeConversationId === null;
    if (!live) {
      setSending(true);
      if (wasNew && !options.ephemeral) setTitlePending(true);
    }
    const userMsg: ChatMessage = {
      id: nextId("u"),
      role: "user",
      content: text.trim(),
      createdAt: new Date().toISOString(),
      attachmentIds: attachmentIds.length ? attachmentIds : undefined,
      command: command?.name,
    };
    // Only a per-instance override (compare panes) is sent; otherwise the backend
    // resolves the stored `main` binding. `selection` is just the display label.
    const override = options.selection?.();
    const selection = override ?? model ?? effectiveSelection();
    const assistantId = nextId("a");
    const assistantMsg: ChatMessage = {
      id: assistantId,
      role: "assistant",
      model: selection?.model,
      content: "",
      blocks: [],
      streaming: true,
      queued: true,
      createdAt: new Date().toISOString(),
    };
    const showTurn = (): void =>
      setMessages((m) => {
        m.push(userMsg, assistantMsg);
      });
    const hideTurn = (): void => {
      setMessages(
        reconcileTranscript(
          messages.filter((m) => m.id !== userMsg.id && m.id !== assistantId),
        ),
      );
      setSending(false);
      setTitlePending(false);
    };
    if (!live) showTurn();

    let created: ChatSendDTO;
    const agent = options.agent?.(wasNew);
    const folders = wasNew ? options.folders?.() : undefined;
    const body = {
      prompt: text.trim(),
      conversation_id: activeConversationId ?? undefined,
      endpoint_id: override?.endpointId,
      model: override?.model,
      attachment_ids: attachmentIds,
      ephemeral: wasNew && options.ephemeral ? true : undefined,
      project_id: wasNew ? options.projectId?.() : undefined,
      folders: folders?.length
        ? folders.map(({ path, writable }) => ({ path, writable }))
        : undefined,
      private: wasNew && options.private?.() ? true : undefined,
      permission_level: options.permission?.(),
      effort: options.effort?.(),
      agent,
      continues_message_id: continuesMessageId,
      // Never an expansion: the backend decides what a command means.
      command: command ?? undefined,
      file_refs: fileRefs?.length ? fileRefs : undefined,
      // Injection rows ride only the live stream, so a view with none asks again.
      reshow_context:
        !wasNew &&
        !messages.some((m) => m.blocks?.some((b) => b.kind === "context"))
          ? true
          : undefined,
    };
    const onThread = holdThread();
    const started = live ? undefined : announceStart();
    const refused = (why: string): false => {
      // A queued send drew nothing, and the live run is not ours to end. Nor is anything on
      // screen once the operator has moved to another thread.
      if (!live && onThread()) hideTurn();
      started?.(null);
      threadToast(body.conversation_id).error(why);
      return false;
    };
    if (model)
      try {
        await setSelectedModel(model);
      } catch (err) {
        return refused(couldnt("switch the model", err));
      }
    try {
      // A private thread asks for the PIN if the area has locked since it was opened.
      created = await withPrivateAccess(() =>
        api.post<ChatSendDTO>("/chat", body),
      );
    } catch (err) {
      return refused(couldnt("send the message", err));
    }
    started?.(created.run_id ?? null);
    if ("queued_message_id" in created)
      extras.onQueued?.(created.queued_message_id);
    if (!onThread()) {
      leftBehind(created.conversation_id);
      return true;
    }
    bindConversation(created.conversation_id);
    options.onSendAccepted?.();
    if (agent !== undefined) options.onAgentSent?.(agent);
    if ("queued_message_id" in created) {
      // The conversation was busy, so the backend queued this send.
      if (!live) hideTurn();
      await steering.refresh();
      // Attach to a live run this client is not driving.
      if (created.run_id && created.run_id !== foldState.activeRunId)
        void resume.reattachToLiveRun(created.conversation_id);
      return true;
    }
    // The live run ended before the POST landed, so this send got a fresh turn.
    if (live) {
      showTurn();
      setSending(true);
    }
    // The list read fired when `sending` flipped predates the new thread.
    if (wasNew && !options.ephemeral) refreshSessions();
    // Echo the retired stop marker now rather than at run end.
    if (continuesMessageId !== undefined)
      patchById(continuesMessageId, (m) => {
        m.blocked = false;
        m.blockedDetail = undefined;
      });
    await drive.driveRun(created.run_id, assistantId, wasNew);
    return true;
  }

  /** Resume a stopped turn; `messageId` is its branch node id. */
  async function continueTurn(messageId?: string): Promise<void> {
    // No-op while a run is in flight, so "Continue." is not injected as steering.
    if (activeConversationId === null || sending()) return;
    await send(CONTINUE_PROMPT, [], { continuesMessageId: messageId });
  }

  /** Manual fallback for a context-overflow block. The thread is rechecked after the fold, or
   *  `continueTurn` could send into a thread the operator moved to. */
  async function compactAndContinue(messageId?: string): Promise<void> {
    if (activeConversationId === null) return;
    const onThread = holdThread();
    await branching.compactNow();
    if (!onThread()) return;
    await continueTurn(messageId);
  }

  /** Attach to the turn the backend starts for queued messages. With no run, reseat only if
   *  something was due (it may have finished) and Stop isn't holding it. */
  async function followQueued(due: boolean): Promise<void> {
    if (sending()) return;
    const read = await steering.settle();
    if (read === null || sending()) return;
    if (read.run_id === null && (!due || read.waiting_for_operator)) return;
    // The run answers the operator's own queued message, so it is seated like a send.
    await resume.reconcileStaleDecision({
      seat: true,
      onlyIfIdle: () => !sending(),
    });
    // A turn that ended before it was found has no drive to report it.
    options.onTurnComplete?.();
  }

  /** Seat a turn this client never heard of, attaching if it is still running. */
  async function catchUp(): Promise<void> {
    if (untrack(sending)) return;
    await resume.reconcileStaleDecision({ onlyIfIdle: () => !sending() });
    options.onTurnComplete?.();
  }

  /** Stop the turn, resolving once another can start. A second press joins the first. */
  function cancel(): Promise<void> {
    if (cancelling?.onThread()) return cancelling.done;
    const onThread = holdThread();
    setStopping(true);
    const mine = {
      onThread,
      done: stopTurn(onThread).finally(() => {
        if (cancelling !== mine) return;
        cancelling = null;
        setStopping(false);
      }),
    };
    cancelling = mine;
    return mine.done;
  }

  /** Cancels server-side first, since a run survives a dropped SSE. */
  async function stopTurn(onThread: () => boolean): Promise<void> {
    const say = threadToast(activeConversationId);
    let runId = foldState.activeRunId;
    if (runId === null && starting?.onThread()) {
      runId = await starting.run;
      // Refused, so whatever asked for it has already put the room back.
      if (runId === null) return;
    }
    // `detached` (transport gave up) counts as in-flight too.
    const target = messages.find((x) => x.streaming || x.detached)?.id;
    let stopped = false;
    if (runId) {
      try {
        // Stop holds the inbox until the next send or an explicit resume.
        await api.post(`/runs/${runId}/cancel`, { hold_inbox: true });
        stopped = true;
      } catch (err) {
        // The local abort below still stops the UI.
        say.error(couldnt("stop the reply", err));
      }
    }
    // Everything below ends the turn on screen, which is another thread's by now.
    if (!onThread()) return;
    foldState.activeRunId = null;
    // `stop`, not `supersede`: the drive must still run its teardown and reconcile.
    const ended = drive.stop();
    let settled = true;
    setMessages((m) => {
      const row = m.find((x) => x.streaming || x.detached);
      const id = row?.id ?? target;
      if (row) {
        row.streaming = false;
        row.queued = false;
        row.detached = false;
      }
      // Marked now rather than when the thread is re-read, so the marker doesn't pop in.
      if (stopped && id !== undefined) settled = markStopped(m, id);
    });
    setSending(false);
    // The drive's teardown also reads the inbox, but a detached drive skips it.
    void steering.refresh();
    // A kept draft would be seeded into the next park under a different question.
    approvals.clearParkDraft();
    // A caller may send next, and the stopped turn's teardown would end that turn too.
    await ended;
    // Read before a caller sends: its rows would keep the answer given back off the screen.
    if (!settled && onThread()) await resume.reseatAfterRun();
  }

  /** Pause the unattended work the waiting turn is behind. Resolves false when it couldn't. */
  async function makeRoom(): Promise<boolean> {
    const runId = foldState.activeRunId;
    if (runId === null) return false;
    const say = threadToast(activeConversationId);
    try {
      await api.post(`/runs/${runId}/make-room`);
      return true;
    } catch (err) {
      say.error(couldnt("pause it", err));
      return false;
    }
  }

  const branching = createBranchingOps({
    messages,
    setMessages,
    setUsage,
    setSnapshots,
    conversationId: () => activeConversationId,
    holdThread,
    leftBehind,
    announceStart,
    sending,
    setSending,
    patchById,
    overrideSelection: () => options.selection?.(),
    driveRun: (runId, assistantId) => drive.driveRun(runId, assistantId),
    reattachToLiveRun: (id) => resume.reattachToLiveRun(id),
    askRestore,
    onTurnComplete: () => options.onTurnComplete?.(),
  });

  // Cold-read reattach. A run with a settled turn here is skipped, as replaying it would
  // double every delta. Deferred past the flush: reading and writing the seed is barred here.
  createEffect(
    () => options.activeRun?.(),
    (ar) => {
      if (!ar) return;
      onFlush(() => {
        if (ar.id === reattachedRunId || ar.id === foldState.activeRunId)
          return;
        if (messages.some((m) => m.runId === ar.id && !m.streaming)) return;
        reattachedRunId = ar.id;
        if (!options.ephemeral && options.untitled?.()) setTitlePending(true);
        void drive.reattachRun(ar.id, attachOptions(ar));
      });
    },
  );

  return {
    messages,
    /** The thread being written into: the new id from the moment `POST /chat` answers,
     *  before `key()` catches up. Anything naming the thread on screen must read this. */
    conversationId: boundConversationId,
    /** Newest last. */
    snapshots,
    toggleSnapshotKeeper: branching.toggleSnapshotKeeper,
    sending,
    /** Stop was pressed and the turn has not let go yet. */
    stopping,
    /** The live turn's model request failed and is being sent again. */
    retrying: (): boolean =>
      messages.some((m) => m.streaming === true && m.retrying === true),
    resumed,
    errored,
    /** Reconnects ran out; the run may still be alive and awaiting re-attach. */
    detached: drive.detached,
    awaitingKind: approvals.awaitingKind,
    /** What the live turn is parked on, or null; rendered by the dock. */
    park: approvals.park,
    titlePending,
    reattaching: drive.reattaching,
    usage,
    stats,
    tasks,
    plan,
    runClock,
    runQueue,
    makeRoom,
    /** The run currently streaming into this store, or null. Not reactive. */
    activeRunId: () => foldState.activeRunId,
    /** The same run, read reactively off the transcript (see `liveRunIdOf`). */
    liveRunId: () => liveRunIdOf(messages, foldState.activeRunId),
    /** The resume point for a reattach. */
    lastSeq: () => foldState.maxFoldedSeq,
    send,
    continueTurn,
    compactAndContinue,
    cancel,
    inbox: steering.inbox,
    withdrawQueued: steering.withdraw,
    editQueued: (id: string, text: string) => steering.edit(id, text),
    holdQueued: (id: string, held: boolean) => steering.hold(id, held),
    /** Releases a Stop's hold. */
    resumeInbox: steering.resume,
    /** Text handed back to the composer; the screen prefills it, then clears it. */
    undeliveredDraft: steering.undeliveredDraft,
    clearUndeliveredDraft: steering.clearUndeliveredDraft,
    /** Hand back text from a refused send made outside the composer. */
    stashDraft: steering.stash,
    reattachRun: drive.reattachRun,
    catchUp,
    resolvePark: approvals.resolvePark,
    /** Unsubmitted dock input, held here because a re-derived park unmounts the dock. */
    parkDraft: approvals.parkDraft,
    patchParkDraft: approvals.patchParkDraft,
    resolveHostCommands: approvals.resolveHostCommands,
    regenerate: branching.regenerate,
    edit: branching.edit,
    switchVersion: branching.switchVersion,
    rewind: branching.rewind,
    compactNow: branching.compactNow,
    /** Composed here because it needs the reactive bound id. */
    compacting: (): boolean => {
      const id = boundConversationId();
      return id !== null && branching.isCompacting(id);
    },
    removeMessage: branching.removeMessage,
    toggleMessagePin: branching.toggleMessagePin,
  };
}
