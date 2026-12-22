/**
 * The main chat room's controller: its stream, the thread it is seated on and that thread's
 * history. It lives under a never-disposed root rather than in the screen, so a run keeps
 * streaming while the operator is on another page. Compare panes make their own streams.
 *
 * Which thread it is seated on is the URL's to say (`useThreadRoute.ts`).
 */

import {
  createEffect,
  createMemo,
  createSignal,
  flush,
  onCleanup,
  type Accessor,
} from "solid-js";
import { createAppRoot } from "~/lib/appRoot";
import {
  setAwaitingKind,
  setChatBusy,
  setChatThreadId,
  setRunErrored,
} from "~/lib/stores/chatActivity";
import { markConversationRead } from "~/lib/stores/notifications";
import { showProject } from "~/lib/stores/projects";
import { moveDraft, toast } from "~/ui";
import { agentToSend } from "~/features/agents/model";
import { toWindowSpec } from "~/features/plugins/windows";
import { windowActions } from "~/lib/stores/pluginWindows";
import {
  privateUnlocked,
  refreshPrivateStatus,
  stagedPrivate,
} from "~/features/private";
import { markLocked, pinRequest } from "~/features/private/store";
import { stagedProjectId } from "~/lib/stores/stagedProject";
import { couldnt } from "./couldnt";
import {
  dropGoneDrafts,
  fetchIsPrivate,
  isRefusedByLock,
} from "./data/conversations";
import {
  refreshSessions,
  useChatSessions,
  useUnfilteredSessions,
} from "./data/sessions";
import { effortToSend, seatEffort } from "./effortSeat";
import { createHistoryLoad, watchLateRuns } from "./historyLoad";
import type { HistoryStatus } from "./historyStatus";
import {
  DEFAULT_PERMISSION_LEVEL,
  type ChatSession,
  type ChatSummary,
  type PermissionLevel,
} from "./model";
import { BARE_VISIT, sameVisit, type NewThreadVisit } from "./newThreadVisit";
import { seatPermission } from "./permissionSeat";
import { areaShut } from "./privateArea";
import { createReadOnView } from "./readOnView";
import { gatherLeft, provideWaiting, returnDraft } from "./returnedDrafts";
import { forgetStoredScroll } from "./scrollMemory";
import { createChatStream } from "./stream/chatStream";
import { fileDrafts, threadDraftKey, type Filing } from "./threadDrafts";
import { createThreadFilings } from "./threadFilings";
import { provideRoom } from "./whileShown";

export interface MainChat {
  /** The thread the room is seated on; null is a new one. A new thread takes its backend
   *  id as soon as its first message is accepted, while that turn still streams. */
  currentId: Accessor<string | null>;
  /** Move the room to a thread. Only the thread route calls this: any other surface goes
   *  through `openThread` and `newThread`, or the URL would name a different thread. `at`
   *  says which new thread a null id is. */
  seat: (id: string | null, at?: NewThreadVisit) => void;
  /** Marks the open thread, returning whether the room has stayed on it. */
  holdSeat: () => () => boolean;
  /** The new thread the room is on, or the last one it was on. */
  visit: Accessor<NewThreadVisit>;
  /** The new threads whose first message has no answer yet, the open one's included. */
  waiting: () => readonly NewThreadVisit[];
  /** The key the open thread's unsent draft is kept under. */
  draftKey: Accessor<string>;
  /** The project the thread just created here was filed under, for as long as the list has
   *  no row to say so. */
  createdIn: Accessor<string | undefined>;
  /** The thread this room's first turn has just created, until the URL names it. */
  adopted: Accessor<string | null>;
  releaseAdopted: () => void;
  /** The open thread's row in the list. */
  summary: Accessor<ChatSummary | undefined>;
  /** What the open thread is called, or undefined until something has said. */
  title: Accessor<string | undefined>;
  /** Whether the lock hides a thread, open or not. */
  isShut: (id: string) => boolean;
  /** While the area is shut, ask whether another window has moved the open thread into it.
   *  Only its filing is asked for, so an ordinary thread's transcript, scroll and live run
   *  are left alone. A thread hidden only because nothing had filed it is asked about
   *  instead, and is shown again if it turns out ordinary. */
  checkFiling: () => Promise<void>;
  /** Take the backend's word that the lock hides a thread, for a stream it refused: another
   *  window can have locked the area or moved the thread without this one hearing. Resolves
   *  once the lock has been read again. */
  refusedByLock: (id: string) => Promise<void>;
  /** How the open thread, or the one staged, is filed. */
  filing: Accessor<Filing>;
  /** Where the open thread's history read stands. */
  history: Accessor<HistoryStatus>;
  /** Why that read failed, in the backend's words. */
  historyError: Accessor<string | undefined>;
  /** Read the open thread's history again. */
  reloadHistory: () => void;
  /** The same for a thread the operator picked again; a live transcript is left alone. */
  reselect: () => void;
  stream: ReturnType<typeof createChatStream>;
  /** Rises each time the stream reports the agent starting a browser. The stream
   *  outlives the room, so the room's browser state reacts to this rather than being
   *  handed a callback. */
  browserOpenedSeq: Accessor<number>;
  /** How far the model may go in the open thread. Sent on every turn and persisted per
   *  conversation; seated from the loaded thread, and the default for a new one. */
  permission: Accessor<PermissionLevel>;
  setPermission: (level: PermissionLevel) => void;
  /** Whether the level above stands in for one still loading (`seatPermission`). */
  permissionPending: Accessor<boolean>;
  /** The open thread's effort level ("" runs at the endpoint's), seated from the loaded
   *  thread and named by the next send once the operator picks one (`effortSeat.ts`). */
  effort: Accessor<string>;
  setEffort: (level: string) => void;
  /** The agent the operator picked for the open thread and no send has yet confirmed. The
   *  composer shows it over the thread's stored agent, and the next send names it. */
  agentChoice: Accessor<string | undefined>;
  setAgentChoice: (name: string) => void;
}

let _mainChat: MainChat | undefined;

/** The app-wide chat room controller, created once and reused across mounts. */
export function mainChat(): MainChat {
  if (_mainChat) return _mainChat;
  // Outside the root below: the list has an app root of its own, and they don't nest.
  const sessions = useChatSessions();
  const unfilteredSessions = useUnfilteredSessions();
  return (_mainChat = createAppRoot(() => {
    const [currentId, setCurrentId] = createSignal<string | null>(null);
    // Plain copies for callbacks, whose signal reads lag a write in the same tick.
    let seated: string | null = null;
    let running = false;
    const [adopted, setAdopted] = createSignal<string | null>(null);
    // The thread whose first turn is streaming here: its transcript is ahead of the backend.
    const [firstTurnOf, setFirstTurnOf] = createSignal<string | null>(null);
    const filings = createThreadFilings();
    provideRoom({ isShut: filings.isShut, current: () => seated });
    const [visit, setVisit] = createSignal<NewThreadVisit>(BARE_VISIT, {
      equals: sameVisit,
    });
    let visiting: NewThreadVisit = BARE_VISIT;
    let moves = 0;
    const seat = (id: string | null, at: NewThreadVisit = BARE_VISIT): void => {
      const another = id === null && at.visit !== visiting.visit;
      if (id === null) {
        visiting = at;
        setVisit(at);
      }
      if (id === seated && !another) return;
      // The choices below are dropped by a change of id, which this isn't.
      if (id === seated) resetChoices();
      // Before the composer can write under this key: the list may not have said yet.
      if (id !== null) {
        fileDrafts(id, "unknown");
        filings.suspect(null);
      }
      seated = id;
      moves++;
      setAdopted(null);
      setCurrentId(id);
    };
    const holdSeat = (): (() => boolean) => {
      const at = moves;
      return () => moves === at;
    };
    const [permission, setLevel] = createSignal<PermissionLevel>(
      DEFAULT_PERMISSION_LEVEL,
    );
    // The thread the level above was chosen for, which is how `seatPermission` tells a
    // choice for this thread from the last thread's level.
    let permissionOwner: string | null = null;
    const [browserOpenedSeq, setBrowserOpenedSeq] = createSignal(0);
    const [permissionPending, setPermissionPending] = createSignal(false);
    const setPermission = (level: PermissionLevel): void => {
      permissionOwner = seated;
      setLevel(level);
    };
    const [effort, setEffortValue] = createSignal("");
    // The thread the effort above was picked on (`effortSeat.ts`).
    let effortOwner: string | null = null;
    const setEffort = (level: string): void => {
      effortOwner = seated;
      setEffortValue(level);
    };
    const [agentChoice, setChoice] = createSignal<string | undefined>(
      undefined,
    );
    const [agentSent, setAgentSent] = createSignal<string | undefined>(
      undefined,
    );
    // The thread the choice above was made for: a switch drops it, an adoption doesn't.
    let agentOwner: string | null = null;
    const setAgentChoice = (name: string): void => {
      agentOwner = seated;
      setChoice(name);
    };
    const resetChoices = (): void => {
      setLevel(DEFAULT_PERMISSION_LEVEL);
      setEffortValue("");
      setChoice(undefined);
      setAgentSent(undefined);
    };
    // What each unanswered first message was sent with. Read back when it is answered: by
    // then the operator may have staged something else.
    const unanswered = new Set<NewThreadVisit>();
    let creating: NewThreadVisit = BARE_VISIT;
    const [createdIn, setCreatedIn] = createSignal<string | undefined>();
    /** The backend lists one project scope, and a thread just created must be in it, or it
     *  has no row in the rail. */
    const listUnder = (created: NewThreadVisit): void => {
      if (created.projectId === undefined) return;
      void showProject(created.projectId).catch((err: unknown) =>
        toast.error(couldnt("show the thread's project", err)),
      );
    };
    /** The new thread has its backend id. It is the same thread, so what the operator
     *  chose and typed for it moves across before the seat does; anything left behind
     *  would read as another thread's. */
    const adopt = (id: string): void => {
      permissionOwner = id;
      effortOwner = id;
      agentOwner = id;
      filings.file([{ id, private: creating.private }]);
      moveDraft(creating.draft, threadDraftKey(id));
      setCreatedIn(creating.projectId);
      listUnder(creating);
      setFirstTurnOf(id);
      seated = id;
      setCurrentId(id);
      setAdopted(id);
    };
    const { loaded, fromLoaded, history, historyError, reloadHistory } =
      createHistoryLoad(currentId, firstTurnOf);
    const stream = createChatStream(
      fromLoaded((s) => s.messages),
      currentId,
      {
        visit: () => visit().visit,
        onSendAccepted: () => {
          if (seated !== null) return;
          unanswered.delete(creating);
          // The stream bound itself to the new id in this same tick.
          flush();
          const id = stream.conversationId();
          if (id !== null) adopt(id);
        },
        onTurnComplete: () => refreshSessions(),
        // Reached at call time: declared below.
        onRefusedByLock: (id) => refusedByLock(id),
        initialContext: fromLoaded((s) => s.context),
        initialStats: fromLoaded((s) => s.stats),
        // For a reload mid-stream, which has to attach to the run it finds.
        activeRun: fromLoaded((s) => s.activeRun),
        untitled: fromLoaded((s) => s.untitled),
        initialSnapshots: fromLoaded((s) => s.snapshots),
        projectId: stagedProjectId,
        private: stagedPrivate,
        permission,
        effort: () =>
          effortToSend({
            choice: effort(),
            owner: effortOwner,
            currentId: currentId(),
          }),
        agent: (isNewThread) =>
          agentToSend({
            choice: agentChoice(),
            sent: agentSent(),
            isNewThread,
          }),
        onAgentSent: setAgentSent,
        onEditReturned: (id, text) => returnDraft(threadDraftKey(id), text),
        onBrowserOpened: () => setBrowserOpenedSeq((n) => n + 1),
        onPluginWindowOpened: (opened) =>
          windowActions.open(
            { ...toWindowSpec(opened), untold: filing() !== "ordinary" },
            { width: window.innerWidth, height: window.innerHeight },
          ),
        // A run can move the level itself (plan mode); the next send must not undo it.
        onPermissionChanged: (level) => {
          setPermission(level);
          setPermissionPending(false);
        },
      },
    );
    const send: typeof stream.send = async (...args) => {
      if (seated !== null || stream.sending()) return stream.send(...args);
      const mine: NewThreadVisit = {
        ...visiting,
        projectId: stagedProjectId(),
        private: stagedPrivate(),
      };
      creating = mine;
      unanswered.add(mine);
      try {
        const sent = await stream.send(...args);
        // Still unanswered here: it was accepted after the operator had left it.
        if (sent && unanswered.has(mine)) listUnder(mine);
        return sent;
      } finally {
        unanswered.delete(mine);
        gatherLeft();
      }
    };
    provideWaiting(() => [...unanswered]);
    const summary = createMemo(() => {
      const id = currentId();
      return id === null ? undefined : sessions()?.find((s) => s.id === id);
    });
    const loadedTitle = fromLoaded((s) => s.title);
    const title = createMemo(
      () =>
        summary()?.title ??
        loadedTitle() ??
        (history() === "idle" ? "New thread" : undefined),
    );
    createEffect(
      () => ({ id: currentId(), stored: loaded()?.effort }),
      ({ id, stored }) => {
        const next = seatEffort({
          currentId: id,
          owner: effortOwner,
          stored,
        });
        if (next === null) return;
        effortOwner = next.owner;
        setEffortValue(next.value);
      },
    );
    createEffect(
      () => currentId(),
      (id) => {
        if (id === agentOwner) return;
        agentOwner = id;
        setChoice(undefined);
        setAgentSent(undefined);
      },
    );
    // Seated on every pass, not only once the load lands: a send in the gap between the
    // click and the fetch would carry the previous thread's level onto this one.
    createEffect(
      () => ({ id: currentId(), stored: loaded()?.permission }),
      ({ id, stored }) => {
        const next = seatPermission({
          currentId: id,
          owner: permissionOwner,
          stored,
        });
        if (next) {
          permissionOwner = next.owner;
          setLevel(next.level);
          setPermissionPending(next.provisional);
        }
      },
    );
    const filing = createMemo((): Filing => {
      const id = currentId();
      if (id !== null) return filings.of(id);
      return visit().private ? "private" : "ordinary";
    });
    let filedFrom: ChatSession | undefined;
    createEffect(loaded, (session) => {
      // A read kept from an earlier visit to the thread can be older than what is known.
      if (!session || session === filedFrom) return;
      filedFrom = session;
      filings.file([session]);
    });
    const fileRefused = (id: string): void => {
      forgetStoredScroll();
      filings.file([{ id, private: true }]);
    };
    createEffect(
      () => (history() === "locked" ? currentId() : null),
      (id) => {
        if (id !== null) fileRefused(id);
      },
    );
    const checkFiling = async (): Promise<void> => {
      if (!areaShut()) return;
      const suspected = filings.suspected();
      if (suspected !== null) {
        const isPrivate = await fetchIsPrivate(suspected);
        if (isPrivate) fileRefused(suspected);
        else if (isPrivate === false && filings.of(suspected) === "unknown")
          filings.file([{ id: suspected, private: false }]);
        return;
      }
      const id = currentId();
      if (id === null || filings.isShut(id)) return;
      if (await isRefusedByLock(id)) fileRefused(id);
    };
    const refusedByLock = async (id: string): Promise<void> => {
      fileRefused(id);
      markLocked();
      await refreshPrivateStatus().catch(() => undefined);
    };
    // Hidden without waiting to be told: a thread whose read has opened the PIN prompt, and
    // one that nothing had filed when the lock fell.
    createEffect(
      () => ({
        id: filing() === "unknown" ? currentId() : null,
        asking:
          history() === "loading" &&
          sessions() !== undefined &&
          pinRequest()?.mode === "unlock",
        open: privateUnlocked(),
      }),
      ({ id, asking, open }, prev) => {
        if (id !== null && (asking || (prev?.open && !open)))
          filings.suspect(id);
      },
    );
    // Every listed thread, not only the open one: a draft can outlive a move in or out of
    // the area made from the rail, another tab or an earlier build.
    createEffect(unfilteredSessions, (list, prev) => {
      if (!list) return;
      filings.file(list);
      const open = new Set(prev?.filter((s) => !s.private).map((s) => s.id));
      if (list.some((s) => s.private && open.has(s.id))) forgetStoredScroll();
      const listed = new Set(list.map((s) => s.id));
      if (!prev || prev.some((s) => !listed.has(s.id)))
        void dropGoneDrafts(listed);
    });
    // A backgrounded tab throttles the SSE reader until it stalls, so replay from the last
    // folded event on return. No-op when nothing is in flight.
    const resume = () => {
      const runId = stream.activeRunId();
      const inFlight =
        stream.sending() || stream.messages.some((m) => m.streaming);
      if (runId && inFlight) {
        void stream.reattachRun(runId, { fromSeq: stream.lastSeq() });
      }
    };
    const [pageVisible, setPageVisible] = createSignal(
      document.visibilityState === "visible",
    );
    const onVisible = () => {
      const visible = document.visibilityState === "visible";
      setPageVisible(visible);
      if (visible) resume();
    };
    document.addEventListener("visibilitychange", onVisible);
    window.addEventListener("online", resume);
    onCleanup(() => {
      document.removeEventListener("visibilitychange", onVisible);
      window.removeEventListener("online", resume);
    });
    // The rail, the favicon and the ambient field read these from any page.
    createEffect(
      () => stream.sending(),
      (sending) => {
        running = sending;
        setChatBusy(sending);
        if (!sending) setFirstTurnOf(null);
      },
    );
    createEffect(
      () => currentId(),
      (id) => {
        setChatThreadId(id);
      },
    );
    // Each row's activity is the backend's, so the list is re-read as a turn starts too.
    createEffect(
      () => stream.sending(),
      (sending) => {
        if (sending) refreshSessions();
      },
      { defer: true },
    );
    createEffect(
      () => stream.errored(),
      (errored) => {
        setRunErrored(errored);
      },
    );
    createEffect(
      () => stream.awaitingKind(),
      (kind) => {
        setAwaitingKind(kind);
      },
    );
    const readOnView = createReadOnView(markConversationRead);
    createEffect(
      () => ({ id: currentId(), visible: pageVisible() }),
      ({ id, visible }) => readOnView(id, visible),
    );
    watchLateRuns({
      currentId,
      history,
      reloadHistory,
      sending: stream.sending,
      activeRunId: stream.activeRunId,
    });
    return {
      currentId,
      seat,
      holdSeat,
      visit,
      waiting: () => [...unanswered],
      draftKey: () => {
        const id = currentId();
        return id === null ? visit().draft : threadDraftKey(id);
      },
      createdIn,
      adopted,
      releaseAdopted: () => setAdopted(null),
      summary,
      title,
      isShut: filings.isShut,
      checkFiling,
      refusedByLock,
      filing,
      browserOpenedSeq,
      history,
      historyError,
      reloadHistory,
      reselect: () => {
        if (!running) reloadHistory();
      },
      stream: { ...stream, send },
      permission,
      setPermission,
      permissionPending,
      effort,
      setEffort,
      agentChoice,
      setAgentChoice,
    } satisfies MainChat;
  }));
}
