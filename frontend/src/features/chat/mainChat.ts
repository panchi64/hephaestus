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
import { moveDraft } from "~/ui";
import { agentToSend } from "~/features/agents/model";
import { toWindowSpec } from "~/features/plugins/windows";
import { windowActions } from "~/lib/stores/pluginWindows";
import { stagedPrivate } from "~/features/private";
import { pinRequest } from "~/features/private/store";
import { stagedProjectId } from "~/lib/stores/stagedProject";
import { refreshSessions, useChatSessions } from "./data/sessions";
import { effortToSend, seatEffort } from "./effortSeat";
import { createHistoryLoad, watchLateRuns } from "./historyLoad";
import type { HistoryStatus } from "./historyStatus";
import {
  DEFAULT_PERMISSION_LEVEL,
  type ChatSummary,
  type PermissionLevel,
} from "./model";
import {
  BARE_VISIT,
  sameVisit,
  threadDraftKey,
  type NewThreadVisit,
} from "./newThreadVisit";
import { seatPermission } from "./permissionSeat";
import { createReadOnView } from "./readOnView";
import { returnDraft } from "./returnedDrafts";
import { createChatStream } from "./stream/chatStream";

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
  /** The last open thread known to be filed in the Private area. It outlives the seat and
   *  the list row, which are both gone once the area locks. */
  privateId: Accessor<string | null>;
  /** Where the open thread's history read stands. */
  history: Accessor<HistoryStatus>;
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
  return (_mainChat = createAppRoot(() => {
    const [currentId, setCurrentId] = createSignal<string | null>(null);
    // Plain copies for callbacks, whose signal reads lag a write in the same tick.
    let seated: string | null = null;
    let running = false;
    const [adopted, setAdopted] = createSignal<string | null>(null);
    // The thread whose first turn is streaming here: its transcript is ahead of the backend.
    const [firstTurnOf, setFirstTurnOf] = createSignal<string | null>(null);
    const [privateId, setPrivateId] = createSignal<string | null>(null);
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
    /** The new thread has its backend id. It is the same thread, so what the operator
     *  chose and typed for it moves across before the seat does; anything left behind
     *  would read as another thread's. */
    const adopt = (id: string): void => {
      permissionOwner = id;
      effortOwner = id;
      agentOwner = id;
      moveDraft(creating.draft, threadDraftKey(id));
      if (creating.private) setPrivateId(id);
      setCreatedIn(creating.projectId);
      setFirstTurnOf(id);
      seated = id;
      setCurrentId(id);
      setAdopted(id);
    };
    const { loaded, fromLoaded, history, reloadHistory } = createHistoryLoad(
      currentId,
      firstTurnOf,
    );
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
          windowActions.open(toWindowSpec(opened), {
            width: window.innerWidth,
            height: window.innerHeight,
          }),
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
        return await stream.send(...args);
      } finally {
        unanswered.delete(mine);
      }
    };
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
    // A private thread is known by its row, by the backend's refusal, or by the PIN prompt
    // its read opened. An unlisted thread is the only one that prompt can be about.
    createEffect(
      () => ({
        id: currentId(),
        row: summary(),
        refused: history() === "locked",
        asking:
          history() === "loading" &&
          sessions() !== undefined &&
          pinRequest()?.mode === "unlock",
      }),
      ({ id, row, refused, asking }) => {
        if (id === null) return;
        if (row ? row.private : refused || asking) setPrivateId(id);
        else if (row) setPrivateId(null);
      },
    );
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
      privateId,
      browserOpenedSeq,
      history,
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
