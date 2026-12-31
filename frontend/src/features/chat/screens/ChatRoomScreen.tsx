import {
  Show,
  createEffect,
  createMemo,
  createSignal,
  onCleanup,
  onFlush,
  onSettled,
} from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Composer,
  StatusBar,
  StatusCell,
  cx,
  toast,
  type ComposerMenuItem,
  type PickMode,
} from "~/ui";
import {
  conversationGrantsRevision,
  closeThread,
  fetchOwnCallsign,
  newThread,
  openThread,
  refreshSessions,
  subagentShortName,
  titleReveals,
} from "../data";
import { mainChat } from "../mainChat";
import { provideComposer, returnDraft } from "../returnedDrafts";
import { createRoomAttachments } from "../roomAttachments";
import { fileDrafts } from "../threadDrafts";
import { ThreadGate } from "../components/ThreadGate";
import { DEFAULT_EFFORT } from "~/lib/effort";
import {
  effectiveEndpoint,
  effectiveUsesEffort,
  selectedModelLabel,
  sendBlockedReason,
} from "~/lib/stores/models";
import { setStagedFolders, stagedFolders } from "~/lib/stores/stagedFolders";
import {
  setStagedProjectId,
  stagedProjectId,
} from "~/lib/stores/stagedProject";
import { stagedPrivate } from "~/features/private";
import { projectById, projectsListing } from "~/lib/stores/projects";
import { createSettled } from "~/lib/settled";
import { directoryLabel } from "../addDirectory";
import { createThreadFolders } from "../threadFolders";
import { ChatRoomHeader } from "../components/ChatRoomHeader";
import { ChatViewportMounts } from "../components/ChatViewportMounts";
import { AgentDirectoryContext, type AgentDirectory } from "../agentDirectory";
import { AllowHostContext, type AllowHost } from "../allowHostContext";
import { AgentAnnouncer } from "../components/AgentAnnouncer";
import { AgentAskDock } from "../components/AgentAskDock";
import { allowDomain } from "../data/egress";
import { stopThreadAgents } from "../data/subagents";
import { stopRoute } from "../stopRoute";
import {
  ComposerHeaderAside,
  ComposerHeaderStatus,
} from "../components/ComposerHeaderStatus";
import { createConversationStatus } from "../components/ConversationStatus";
import { ParkDock } from "../components/ParkDock";
import { QueueChoiceDock } from "../components/QueueChoiceDock";
import { EffortControl } from "../components/EffortControl";
import { PermissionControl } from "../components/PermissionControl";
import { AgentControl } from "../components/AgentControl";
import { ProjectControl } from "../components/ProjectControl";
import { useAgentsSettled } from "~/features/agents/data";
import { agentDisplayName, threadAgentName } from "~/features/agents/model";
import { ThreadRecap } from "../components/ThreadRecap";
import { TranscriptView } from "../components/TranscriptView";
import { ModelPicker } from "~/app/ModelPicker";
import { createBrowserState } from "../browserState";
import { createConversationActions } from "../conversationActions";
import { registerChatRoomKeymap } from "../chatRoomKeymap";
import { useChatViewport } from "../useChatViewport";
import { createThreadChanges } from "../branchState";
import { chatAsks, rosterCounts } from "../subagentRoster";
import { launchCount } from "../blocks";
import { createSubagentsState } from "../subagentsState";
import { watchWokenRuns } from "../historyLoad";
import { ScrollStorageContext } from "../scrollMemory";
import { createTranscriptFollow } from "../transcriptScroll";
import { createRenameConversation } from "../components/RenameConversationModal";
import { createComposerCommands } from "../commands/useComposerCommands";
import { createComposerFileRefs } from "../files/useFileRefs";
import { InboxDock } from "../components/InboxDock";
import { createReturningRecall } from "../returningRecall";
import {
  PERMISSION_LEVELS,
  nextPermissionLevel,
  parsePermissionLevel,
} from "../model";
import { NewThreadPlate } from "../components/NewThreadPlate";
import { threadToast } from "../whileShown";
import { noteQueued, withdrawQueued } from "../withdrawQueued";
import { UnreadCell } from "../components/UnreadCell";
import { createRoomReads, unreadLine } from "../roomReads";
import { couldnt } from "../couldnt";

/** Shared by the transcript and composer dock. Only contents are centred, so the scrollbar
 *  stays at the pane's edge. */
const MEASURE = "mx-auto w-full max-w-4xl";

/** The thread the URL names, or why it can't be shown. */
export function ChatRoomScreen(): JSX.Element {
  return (
    <ThreadGate>
      <ChatRoom />
    </ThreadGate>
  );
}

function ChatRoom(): JSX.Element {
  const {
    currentId,
    draftKey,
    holdSeat,
    createdIn,
    summary: currentSummary,
    title,
    filing,
    history,
    historyError,
    reloadHistory,
    stream,
    browserOpenedSeq,
    permission,
    setPermission,
    permissionPending,
    effort,
    setEffort,
    agentChoice,
    setAgentChoice,
  } = mainChat();

  /** The project a staged thread would be scoped to; undefined once saved. */
  const stagedProject = createMemo(() => {
    if (currentId() !== null) return undefined;
    return projectById(stagedProjectId());
  });

  // See `transcriptScroll.ts` for the seating behaviour.
  const transcript = createTranscriptFollow({
    sending: stream.sending,
    resumed: stream.resumed,
    conversationId: currentId,
    boundId: stream.conversationId,
    anchorTurnId: () =>
      stream.messages.findLast((m) => m.role === "user")?.id ?? null,
  });

  const headerTitle = () => title() ?? "Thread";

  /** Which thread the recap was dismissed for; view state only, keyed by thread so one
   *  dismissal doesn't hide the next thread's recap. */
  const [recapDismissed, setRecapDismissed] = createSignal<string | null>(null);
  const recapSummary = createMemo(() =>
    recapDismissed() === currentId() ? undefined : currentSummary(),
  );
  const headerReveal = () => {
    const id = currentId();
    return id ? titleReveals[id] : undefined;
  };

  /** The staged project as the header names it; none for a saved thread (its branch chip covers that). */
  const workspaceHint = (): string | undefined => {
    const project = stagedProject();
    return project ? directoryLabel(project) : undefined;
  };

  const isPrivate = (): boolean => filing() === "private";

  /** A new thread on request; it keeps the current one's project and privacy. From an
   *  already staged composer it changes nothing. */
  const startNew = () =>
    newThread({
      projectId:
        currentId() === null ? stagedProjectId() : currentSummary()?.projectId,
      private: isPrivate(),
    });

  const allowHost = async (host: string): Promise<void> => {
    const id = currentId();
    if (id !== null) await allowDomain(id, host);
  };
  const route = () =>
    stopRoute({
      sending: stream.sending(),
      subagents: subagents.latest(),
    });
  // A typed correction rides the Stop, so no restoring queued message overtakes it. It opens
  // the next turn; `cancel()` reports its own error.
  const stopRun = async (correction?: string, attachmentIds: string[] = []) => {
    const which = route();
    if (which === "none") return;
    if (which === "agents") {
      // An idle thread's Stop carries no correction: the composer's draft stays put.
      const id = currentId();
      if (id === null) return;
      try {
        const stopped = await stopThreadAgents(id);
        toast.info(
          stopped.length > 0
            ? "Sub-agents stopped"
            : "No sub-agents were running",
        );
      } catch (err) {
        // A 409 means a run of the thread's own started meanwhile; its cancel is the stop.
        threadToast(id).error(couldnt("stop the sub-agents", err));
      } finally {
        subagents.refetch();
      }
      return;
    }
    const from = draftKey();
    const onThread = holdSeat();
    // The composer clears its files, like the text, once this returns.
    const files = attachmentIds.length ? attachments.snapshot() : [];
    await stream.cancel();
    if (!correction) return void toast.info("Stopped");
    // The composer cleared the correction on Stop, so one that can't go is put back.
    if (!onThread()) {
      returnDraft(from, correction, files);
      return void toast.info("Stopped");
    }
    toast.info("Stopped. Sending your correction");
    if (!(await sendTurn(correction, attachmentIds, files)))
      returnDraft(draftKey(), correction, files);
  };

  onSettled(() => {
    // The sessions list is a singleton not refetched per mount; catch out-of-band changes.
    refreshSessions();
  });

  // Folder changes and the worktree branch, read once for every consumer; re-read when a turn settles.
  const threadChanges = createThreadChanges(currentId, () =>
    stream.sending() ? 0 : 1,
  );
  const branch = threadChanges.branch;
  const refetchChanges = (): void => {
    threadChanges.changes.refetch();
    branch.refetch();
  };

  const launches = createMemo(() =>
    launchCount(stream.messages.at(-1)?.blocks),
  );
  const subagents = createSubagentsState(
    currentId,
    () => `${stream.sending()}:${launches()}`,
  );

  // A sub-agent's thread is filed with the one that launched it, and most have no row.
  createEffect(
    () => ({
      as: filing(),
      ids: subagents.latest().map((agent) => agent.conversationId),
    }),
    ({ as, ids }) => {
      for (const id of ids) fileDrafts(id, as);
    },
  );

  const browser = createBrowserState(currentId, browserOpenedSeq);
  // Tagged with its thread, so a slow or failed read never names another thread's agent.
  const callsignRead = createSettled(
    createMemo(async () => {
      const id = currentId();
      const parentId = currentSummary()?.parentId;
      if (!id || !parentId) return undefined;
      const name = await fetchOwnCallsign(id, parentId).catch(() => undefined);
      return { id, name };
    }),
  );
  const ownCallsign = (): string | undefined => {
    const read = callsignRead.value();
    return read?.id === currentId() ? read.name : undefined;
  };
  const speaker = (): string =>
    (currentSummary()?.parentId ? ownCallsign() : undefined) ??
    agentDisplayName(threadAgentName(currentSummary()?.agentName));
  const viewport = useChatViewport(currentId, {
    ...stream,
    speaker,
    browser,
    branch: branch.latest,
    changes: threadChanges.changes.latest,
    refetchChanges,
    subagents: subagents.latest,
    refetchSubagents: subagents.refetch,
  });

  watchWokenRuns({
    currentId,
    latestRunId: subagents.latestRunId,
    liveRunId: stream.liveRunId,
    idle: () => !stream.sending() && history() === "ready",
    catchUp: () => void stream.catchUp(),
  });

  const agentCounts = createMemo(() => rosterCounts(subagents.latest()));
  /** Sub-agents waiting on the operator whose ask the panel isn't already showing. */
  const agentAsks = createMemo(() =>
    chatAsks(
      subagents.latest(),
      viewport.isOpen("agents") ? viewport.selectedAgent() : null,
    ),
  );
  const agentsByThread = createMemo(
    () => new Map(subagents.latest().map((a) => [a.conversationId, a])),
  );
  const agentDirectory: AgentDirectory = {
    find: (handle) =>
      handle
        ? subagents.latest().find((agent) => agent.handle === handle)
        : undefined,
    parentName: (agent) => {
      const parent = agentsByThread().get(agent.parentConversationId);
      return parent ? subagentShortName(parent) : speaker();
    },
    open: (agent) => viewport.openAgent(agent.id),
    reportOf: (handle) =>
      stream.messages.findLast((m) => m.reporter === handle)?.id,
    scrollTo: (id) => void transcript.scrollToMessage(id),
  };

  registerChatRoomKeymap({
    viewport,
    focusTranscript: () => transcript.element()?.focus(),
    startNew,
    canStop: () => stream.sending() && !stream.park(),
    stop: () => void stopRun(),
  });

  const { attachments, receive, noteSend } = createRoomAttachments(mainChat());
  const folders = createThreadFolders({
    conversationId: currentId,
    visit: () => mainChat().visit().visit,
    projectId: stagedProjectId,
    staged: stagedFolders,
    setStaged: setStagedFolders,
    working: () => route() !== "none",
  });

  /** Text on its way into the composer: a command picked on the empty thread's plate, or a
   *  refused message coming back. */
  const [prefill, setPrefill] = createSignal<string | null>(null);
  // A parked run has taken the composer's place, so a draft is saved for its return.
  const composerUp = createMemo(() => !stream.park());
  let mounted = true;
  const release = provideComposer({
    key: () => (composerUp() ? draftKey() : null),
    receive: (text, files) => {
      setPrefill((now) => (now ? `${now}\n${text}` : text));
      receive(files);
    },
  });
  onCleanup(() => {
    mounted = false;
    release();
  });
  // Text the stream hands back is always the open thread's.
  createEffect(stream.undeliveredDraft, (text) => {
    if (text === null) return;
    stream.clearUndeliveredDraft();
    onFlush(() => returnDraft(draftKey(), text));
  });

  const rename = createRenameConversation();
  const renameThis = (): void => {
    const id = currentId();
    if (id !== null) rename.open({ id, title: title() ?? "" });
  };

  const actions = createConversationActions({
    conversationId: currentId,
    messages: stream.messages,
    speaker,
    sending: stream.sending,
    removeMessage: stream.removeMessage,
    browser,
    showBrowser: () => viewport.showSurface("browser"),
    onFilesPutBack: refetchChanges,
    onDeleted: closeThread,
    openThread,
  });
  const titleWorking = () => stream.titlePending() || actions.retitling();

  const savedProjectLabel = (): string | undefined => {
    const summary = currentSummary();
    if (!summary?.projectId) return undefined;
    const project = projectById(summary.projectId);
    return project ? directoryLabel(project) : summary.workspace;
  };

  // Shared so `@` and `/` read the same checkout; a memo, or each thread-list refresh would
  // re-read the commands. A just-created thread has no row yet.
  const composerProjectId = createMemo<string | null>(() => {
    const summary = currentSummary();
    if (summary) return summary.projectId ?? null;
    if (currentId() === null) return stagedProjectId() ?? null;
    return (history() === "idle" ? createdIn() : undefined) ?? null;
  });

  // Every `/` action reuses a relay this room already owns. `fork` takes the newest turn.
  const agents = useAgentsSettled(() => composerProjectId() ?? undefined).value;
  const agentValue = (): string =>
    agentChoice() ?? threadAgentName(currentSummary()?.agentName);

  const commands = createComposerCommands(currentId, composerProjectId, {
    compact: (focus) => void stream.compactNow(focus),
    fork: () => {
      const last = stream.messages.at(-1);
      if (last) void actions.fork(last.id);
    },
    retitle: () => void actions.retitle(),
    newThread: startNew,
    setPermissionLevel: (level) => {
      const parsed = parsePermissionLevel(level);
      if (parsed) setPermission(parsed);
      else toast.error(`"${level}" isn't a permission level.`);
    },
  });

  // The `@` menu is shut for a thread with no project.
  const fileRefs = createComposerFileRefs(composerProjectId, currentId);

  /** Both menus behind the Composer's one slot. Each answers only for its own trigger, so
   *  one is open at a time; merging here keeps the design system ignorant of `/` and `@`. */
  const composerMenu = {
    groups: () => [...commands.groups(), ...fileRefs.groups()],
    loading: commands.loading,
    invoked: commands.invoked,
    onQuery: (token: Parameters<typeof commands.onQuery>[0]) => {
      commands.onQuery(token);
      fileRefs.onQuery(token);
    },
    // Routed by id prefix, not fallthrough: an action command legitimately returns null
    // (it ran), which a fallthrough would misread as "not mine".
    onPick: (item: ComposerMenuItem, how: PickMode) =>
      item.id.startsWith("file-")
        ? fileRefs.onPick(item)
        : commands.onPick(item, how),
    onClear: commands.clear,
  };

  /** Resolves `false` only for a refused turn whose composer is still up to restore it;
   *  otherwise the text is returned to that thread's draft here. Actions resolve `true`. */
  const sendTurn = async (
    text: string,
    attachmentIds: string[],
    // Read before the first await: the Composer clears its files once this returns.
    files = attachmentIds.length ? attachments.snapshot() : [],
  ): Promise<boolean> => {
    const intent = commands.consume(text);
    const refs = fileRefs.refsIn(text);
    if (intent.kind === "acted") return true;
    const from = draftKey();
    const sent = await stream.send(text, attachmentIds, {
      command: intent.command,
      fileRefs: refs,
      onQueued: (id) => noteQueued(id, { files, refs }),
    });
    if (sent || (mounted && composerUp() && draftKey() === from)) {
      noteSend(files, sent);
      return sent;
    }
    returnDraft(from, text, files);
    return true;
  };

  // ArrowUp in the empty composer edits the newest queued message; same hold protocol as
  // the bubble and the dock (see `composerRecall.ts`).
  const recall = createReturningRecall({
    draftKey,
    items: () => stream.inbox().items,
    editQueued: (id, text) => void stream.editQueued(id, text),
    holdQueued: (id, held) => void stream.holdQueued(id, held),
  });
  // Leaving the thread releases the hold, or its run would stall on a message nobody edits.
  // It runs after the flush: it reads the edit and the inbox as they are then.
  createEffect(
    () => currentId(),
    () => {
      onFlush(recall.leave);
    },
    { defer: true },
  );
  // A park releases it too: the dock replaces the composer and has its own editor, so a
  // second invisible hold would stall the run.
  createEffect(
    () => Boolean(stream.park()),
    (parked) => {
      if (parked) onFlush(recall.leave);
    },
  );

  // The dock opens from the count chip, and on its own when a Stop leaves the inbox waiting.
  const inbox = stream.inbox;
  const [dockOpen, setDockOpen] = createSignal(false);
  createEffect(
    () => inbox().waiting,
    (waiting) => {
      if (waiting) setDockOpen(true);
    },
  );
  createEffect(
    () => inbox().items.length === 0,
    (empty) => {
      if (empty) setDockOpen(false);
    },
  );
  const dockVisible = () => dockOpen() && inbox().items.length > 0;
  const inboxActions = {
    onEdit: (id: string, text: string) => void stream.editQueued(id, text),
    onWithdraw: (id: string) => {
      const from = draftKey();
      const thread = currentId();
      if (thread === null) return;
      void withdrawQueued(id, {
        items: inbox().items,
        withdraw: (each) => stream.withdrawQueued(each, thread),
        takesFiles: true,
        giveBack: (text, files) => returnDraft(from, text, files),
      });
    },
    onHold: (id: string, held: boolean) => void stream.holdQueued(id, held),
    returnTo: () => {
      const from = draftKey();
      return (text: string) => returnDraft(from, text);
    },
    onResume: () => void stream.resumeInbox(),
  };

  /** Jumps to the newest turn holding an ask (through the follow, so the bottom pin
   *  lets go), else to the tail. */
  const jumpToAsk = (): void => {
    const asking = stream.messages.findLast((m) =>
      m.blocks?.some((b) => b.kind === "approval" || b.kind === "question"),
    );
    const el = asking ? transcript.scrollToMessage(asking.id) : null;
    if (!el) transcript.jumpToLatest();
  };

  const status = createConversationStatus({
    conversationId: currentId,
    stats: stream.stats,
    usage: stream.usage,
    tasks: stream.tasks,
    live: stream.sending,
    liveRunId: stream.liveRunId,
    grantsRevalidate: conversationGrantsRevision,
  });

  const reads = createRoomReads();
  const unread = createMemo(() => {
    const message = unreadLine(reads);
    return message === undefined
      ? undefined
      : {
          message,
          reason: reads.model() ?? reads.projects(),
          onRetry: reads.retry,
        };
  });

  /** No-op while pending: the level in hand is a placeholder to step from. */
  const cyclePermission = () => {
    if (permissionPending()) return;
    setPermission(nextPermissionLevel(permission()));
  };

  /** Height of the title block over the transcript. Measured because it grows with the
   *  workspace hint and the recap. */
  const [overlayHeight, setOverlayHeight] = createSignal(0);
  const overlayObserver = new ResizeObserver((entries) => {
    for (const { target } of entries)
      if (target instanceof HTMLElement) setOverlayHeight(target.offsetHeight);
  });
  onCleanup(() => overlayObserver.disconnect());
  const measureOverlay = (el: HTMLElement) => overlayObserver.observe(el);

  /** The panel covers the composer's slot with the plan being asked about, so the ask goes
   *  under the plan. Drawn in one place at a time: two would each bind the keys. */
  const askedInPanel = createMemo(
    () =>
      viewport.sheetOpen() &&
      viewport.isOpen("plan") &&
      Boolean(stream.park()?.planApproval),
  );
  /** The title of the plan being asked about, where the plan itself isn't right above. Only a
   *  pending record is it: until the next is read, the last draft's still stands. */
  const planAsked = (): string | undefined => {
    const plan = viewport.plan();
    return plan?.status === "pending" && !askedInPanel()
      ? plan.title
      : undefined;
  };
  const parkDock = (): JSX.Element => (
    <Show when={stream.park()}>
      {(park) => (
        <ParkDock
          park={park()}
          draft={stream.parkDraft()}
          onDraft={stream.patchParkDraft}
          planTitle={planAsked()}
          onReadPlan={
            viewport.isOpen("plan")
              ? undefined
              : () => viewport.showSurface("plan")
          }
          onStop={() => void stopRun()}
          onSubmit={(settlement) =>
            stream.resolvePark(park().messageId, settlement)
          }
          // A park and a queued message reach the model on the same resume, so the
          // dock must also make the queue answerable.
          inbox={inbox()}
          inboxActions={inboxActions}
        />
      )}
    </Show>
  );

  return (
    <RoomContexts
      allowHost={allowHost}
      agents={agentDirectory}
      storesScroll={() => filing() === "ordinary"}
    >
      <AgentAnnouncer
        conversationId={currentId()}
        agents={subagents.latest()}
      />
      <div ref={viewport.rowRef} class="flex h-full min-h-0">
        <section class="flex min-h-full min-w-0 flex-1 flex-col">
          {/* The transcript fades under the title block through its own mask. Nothing here
            paints a ground, so the ambient field stays unbroken. */}
          <div class="relative flex min-h-0 flex-1 flex-col">
            <TranscriptView
              stream={stream}
              viewport={viewport}
              actions={actions}
              scroll={transcript}
              conversationId={currentId}
              history={history}
              historyError={historyError}
              onRetryHistory={reloadHistory}
              onWithdrawQueued={inboxActions.onWithdraw}
              returnTo={inboxActions.returnTo}
              measure={MEASURE}
              insetTop={overlayHeight}
              empty={
                <NewThreadPlate
                  speaker={
                    agentChoice() === undefined
                      ? speaker()
                      : agentDisplayName(agentValue())
                  }
                  project={workspaceHint() ?? savedProjectLabel()}
                  model={selectedModelLabel()}
                  level={
                    permissionPending()
                      ? "Reading…"
                      : (PERMISSION_LEVELS.find((l) => l.id === permission())
                          ?.label ?? permission())
                  }
                  private={stagedPrivate()}
                  unread={unread()}
                  commands={commands.all()}
                  onCommand={(name) => setPrefill(`/${name} `)}
                />
              }
            />
            {/* After the transcript in the DOM and with no `z-*`: paint order is DOM order,
              so it stays on top without a stacking context. */}
            <div ref={measureOverlay} class="absolute inset-x-0 top-0">
              <div class="relative">
                <ChatRoomHeader
                  title={headerTitle}
                  reveal={headerReveal}
                  workspaceHint={workspaceHint}
                  working={titleWorking}
                  conversationId={currentId}
                  messageCount={() => stream.messages.length}
                  compacting={stream.compacting}
                  turnLive={stream.sending}
                  viewport={viewport}
                  branch={branch.latest}
                  actions={{
                    rename: renameThis,
                    retitle: () => void actions.retitle(),
                    compact: () => void stream.compactNow(),
                    openBrowser: () => void actions.openBrowser(),
                    copy: actions.copyTranscript,
                    remove: () => void actions.removeConversation(),
                  }}
                />
                {/* Inside the measured overlay, so the transcript's mask hides what is
                  under it; `flow-root` keeps the panel's bottom margin inside. */}
                <div class="flow-root px-6">
                  <ThreadRecap
                    summary={recapSummary}
                    streaming={stream.sending}
                    onDismiss={() => setRecapDismissed(currentId())}
                  />
                </div>
              </div>
            </div>
          </div>

          {/* No top padding: the transcript's fade band is its bottom inset. */}
          <div class="sticky bottom-0 px-10 max-sm:px-6">
            <div class={cx("relative pb-4", MEASURE)}>
              {status.taskRows()}
              {/* A parked run takes the composer's slot and offers only what it waits for. */}
              <Show when={!askedInPanel()}>{parkDock()}</Show>
              <Show when={!stream.park()}>
                <AgentAskDock
                  asking={agentAsks()}
                  onSettled={subagents.refetch}
                />
                <Show when={stream.sending() && stream.runQueue()}>
                  {(queue) => (
                    <QueueChoiceDock
                      queue={queue()}
                      onPause={stream.makeRoom}
                    />
                  )}
                </Show>
                <Show when={dockVisible()}>
                  <InboxDock framed inbox={inbox()} {...inboxActions} />
                </Show>
                <Composer
                  autofocus
                  placeholder={`Message ${
                    agentChoice() === undefined
                      ? speaker()
                      : agentDisplayName(agentValue())
                  }…`}
                  streaming={stream.sending()}
                  stoppable={route() === "agents"}
                  queued={stream.sending() && stream.runQueue() !== null}
                  onStop={(correction, ids) => void stopRun(correction, ids)}
                  onSend={(text, ids) => sendTurn(text, ids)}
                  menu={composerMenu}
                  recall={recall.api}
                  // The backend's context-window refusal, surfaced before the send.
                  sendBlocked={sendBlockedReason()}
                  attachments={attachments}
                  // A sub-agent works in the folders of the thread that started it.
                  folders={currentSummary()?.parentId ? undefined : folders}
                  storageKey={draftKey()}
                  prefill={prefill()}
                  onPrefillConsumed={() => setPrefill(null)}
                  onShiftTab={cyclePermission}
                  headerStart={
                    <ComposerHeaderStatus
                      streaming={stream.sending}
                      stopping={stream.stopping}
                      compacting={stream.compacting}
                      retrying={stream.retrying}
                      detached={stream.detached}
                      runClock={stream.runClock}
                      runQueue={stream.runQueue}
                      activity={() => currentSummary()?.activity}
                      awaitingKind={() => currentSummary()?.awaitingKind}
                      lastOutcome={() => currentSummary()?.lastOutcome}
                      agents={agentCounts}
                      onAgents={() => viewport.showSurface("agents")}
                    />
                  }
                  headerEnd={
                    <ComposerHeaderAside
                      streaming={stream.sending}
                      runClock={stream.runClock}
                      queued={() => inbox().items.length}
                      queuedOpen={dockVisible}
                      onToggleQueued={() => setDockOpen((open) => !open)}
                      branch={() => branch.latest()?.branch}
                    />
                  }
                  // The action tier's echo: a run the backend reports waiting whose ask
                  // this room isn't holding (a driven park uses the dock instead).
                  waiting={
                    !stream.park() &&
                    currentSummary()?.activity === "awaiting_input"
                      ? {
                          tone: currentSummary()?.awaitingKind ?? "approval",
                          onJump: jumpToAsk,
                        }
                      : null
                  }
                  controls={
                    <>
                      <Show
                        when={reads.model() === undefined}
                        fallback={
                          <UnreadCell
                            what="Model"
                            reason={reads.model()}
                            onRetry={reads.retry}
                          />
                        }
                      >
                        <ModelPicker />
                      </Show>
                      <PermissionControl
                        level={permission()}
                        onLevelChange={setPermission}
                        // While an opened thread's level is in flight the seat holds the
                        // strictest as a placeholder; the control reports that.
                        pending={permissionPending()}
                      />
                    </>
                  }
                  overflow={() => (
                    <>
                      <EffortControl
                        value={effort()}
                        onChange={setEffort}
                        fallback={effectiveEndpoint()?.effort ?? DEFAULT_EFFORT}
                        enabled={effectiveUsesEffort()}
                      />
                      <AgentControl
                        agents={agents() ?? []}
                        value={agentValue()}
                        onChange={setAgentChoice}
                      />
                      {/* The project is chosen while staged and only named once saved,
                          since re-pointing would strand the thread's worktree. */}
                      <Show
                        when={currentId() === null}
                        fallback={
                          <Show when={savedProjectLabel()}>
                            {(label) => <StatusCell>{label()}</StatusCell>}
                          </Show>
                        }
                      >
                        <Show
                          when={reads.projects() === undefined}
                          fallback={
                            <UnreadCell
                              what="Project"
                              reason={reads.projects()}
                              onRetry={reads.retry}
                            />
                          }
                        >
                          <ProjectControl
                            projects={projectsListing()?.projects ?? []}
                            value={stagedProjectId()}
                            onChange={setStagedProjectId}
                          />
                        </Show>
                      </Show>
                      {status.narrowItems()}
                    </>
                  )}
                  trailing={status.items()}
                />
              </Show>
              {/* Stands in for the composer's status bar while parked. The container is named
                like the composer's so its cells shorten at the same widths. */}
              <div class="@container/composer">
                <Show when={stream.park()}>
                  <StatusBar
                    edge="box"
                    start={
                      <Show when={stream.detached()}>
                        <StatusCell class="text-alert">Disconnected</StatusCell>
                      </Show>
                    }
                    end={status.items()}
                    class="mt-1.5"
                  />
                </Show>
              </div>
            </div>
          </div>
        </section>

        <ChatViewportMounts
          viewport={viewport}
          foot={<Show when={askedInPanel()}>{parkDock()}</Show>}
        />

        {rename.element}
      </div>
    </RoomContexts>
  );
}

/** What the transcript and the panel both read from the room. */
function RoomContexts(props: {
  allowHost: AllowHost;
  agents: AgentDirectory;
  storesScroll: () => boolean;
  children: JSX.Element;
}): JSX.Element {
  return (
    <AllowHostContext value={props.allowHost}>
      <AgentDirectoryContext value={props.agents}>
        <ScrollStorageContext value={props.storesScroll}>
          {props.children}
        </ScrollStorageContext>
      </AgentDirectoryContext>
    </AllowHostContext>
  );
}
