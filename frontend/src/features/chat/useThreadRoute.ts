/** Keeps the chat room on the thread the URL names. The decisions are `threadRoute.ts`'s. */

import {
  createEffect,
  createMemo,
  onCleanup,
  onFlush,
  onSettled,
  type Accessor,
} from "solid-js";
import { useLocation, useNavigate } from "@solidjs/router";
import {
  lockedByOperator,
  privateUnlocked,
  requestPin,
  setStagedPrivate,
} from "~/features/private";
import { setThreadTitle } from "~/lib/stores/threadTitle";
import { setStagedFolders } from "~/lib/stores/stagedFolders";
import {
  setStagedProjectId,
  stagedProjectId,
} from "~/lib/stores/stagedProject";
import { firstMessageRevision, takeFirstMessage } from "./data/entry";
import { useChatSessions, useChatSessionsFailed } from "./data/sessions";
import { titleReveals } from "./data/titleReveals";
import { mainChat } from "./mainChat";
import {
  BARE_VISIT,
  sameVisit,
  visitOf,
  type NewThreadVisit,
} from "./newThreadVisit";
import { claimOrphans } from "./orphanedDrafts";
import { enterVisit, leaveVisit, returnDraft } from "./returnedDrafts";
import {
  provideThreadNavigator,
  type ThreadNavigator,
} from "./threadNavigation";
import {
  placeOf,
  redirectFor,
  resolveThread,
  sameView,
  seatFor,
  threadPath,
  viewTitle,
  type ThreadSituation,
  type ThreadView,
} from "./threadRoute";

type Entry = Pick<ThreadNavigator, "pathname" | "state">;

/** The new thread the current entry is for, or null away from `/chat/new`. An entry that
 *  holds none, such as one the settings dialog pushed, is the one the room is on. */
function visitAt(entry: Entry): NewThreadVisit | null {
  if (placeOf(entry.pathname()).at !== "new") return null;
  const held = visitOf(entry.state());
  if (held) return held;
  const chat = mainChat();
  const onNew = chat.currentId() === null || chat.adopted() !== null;
  return onNew ? chat.visit() : BARE_VISIT;
}

function createSituation(entry: Entry): () => ThreadSituation {
  const chat = mainChat();
  const sessions = useChatSessions();
  const sessionsFailed = useChatSessionsFailed();
  return () => ({
    place: placeOf(entry.pathname()),
    sessions: sessions(),
    sessionsFailed: sessionsFailed(),
    // Another new thread shares the URL, but not the visit the adopted one was sent from.
    adopted:
      visitAt(entry)?.visit === chat.visit().visit ? chat.adopted() : null,
    isShut: chat.isShut,
    stagedShut: (visitAt(entry)?.private ?? false) && !privateUnlocked(),
    seat: chat.currentId(),
    history: chat.history(),
  });
}

/** What the current URL shows. */
export function useThreadView(): Accessor<ThreadView> {
  const location = useLocation();
  const situation = createSituation({
    pathname: () => location.pathname,
    state: () => location.state,
  });
  return createMemo(() => resolveThread(situation()), { equals: sameView });
}

/** Mounted once, for as long as the app shell is. */
export function useThreadRoute(): void {
  const location = useLocation();
  const navigate = useNavigate();
  followThreadRoute({
    pathname: () => location.pathname,
    state: () => location.state,
    go: (path, options) =>
      navigate(options?.replace ? path + location.search : path, options),
  });
}

/** `useThreadRoute` over any navigator. */
export function followThreadRoute(navigator: ThreadNavigator): void {
  const chat = mainChat();
  onSettled(() => provideThreadNavigator(navigator));
  onSettled(claimOrphans);

  const situation = createSituation(navigator);
  const view = createMemo(() => resolveThread(situation()), {
    equals: sameView,
  });

  // The entry says what is staged. The operator's own change of project goes back into it.
  const visit = createMemo(() => visitAt(navigator), { equals: sameVisit });
  createEffect(
    () => ({
      now: visit(),
      projectId: stagedProjectId(),
      held: visitOf(navigator.state()) !== null,
    }),
    ({ now, projectId, held }, prev) => {
      if (!now) {
        // Left: nothing staged for that thread may reach the next one.
        if (!prev?.now) return;
        setStagedPrivate(false);
        setStagedProjectId(undefined);
        setStagedFolders([]);
        return;
      }
      const arrived = now !== prev?.now;
      if (arrived) {
        setStagedPrivate(now.private);
        setStagedProjectId(now.projectId);
        // Only for another new thread: a change of project arrives here too.
        if (prev?.now && prev.now.visit !== now.visit) setStagedFolders([]);
      }
      const state = arrived ? now : { ...now, projectId };
      if (sameVisit(state, now) && (held || now.visit === null)) return;
      onFlush(() => navigator.go(threadPath(null), { replace: true, state }));
    },
  );

  createEffect(visit, (now, before) => {
    if (now?.draft === before?.draft) return;
    // After the flush, once the composer on screen is on the draft it now shows.
    onFlush(() => {
      if (before) leaveVisit(before);
      if (now) enterVisit(now);
    });
  });

  const seat = createMemo(() => seatFor(view(), situation()));
  createEffect(
    () => ({ id: seat(), at: visit() }),
    ({ id, at }) => {
      if (id !== undefined) chat.seat(id, at ?? undefined);
    },
  );

  const redirect = createMemo(() =>
    redirectFor(placeOf(navigator.pathname()), view()),
  );
  createEffect(redirect, (path) => {
    if (path !== null) onFlush(() => navigator.go(path, { replace: true }));
  });

  // The URL names the adopted thread itself from here, so `/chat/new` is a new one again.
  createEffect(
    () => {
      const place = placeOf(navigator.pathname());
      return place.at === "thread" && place.id === chat.adopted();
    },
    (named) => {
      if (named) chat.releaseAdopted();
    },
  );

  // Sent once the room is seated on the new thread: any earlier it would join the last one.
  createEffect(
    () => ({
      ready:
        view().kind === "new" &&
        chat.currentId() === null &&
        chat.visit().visit === visit()?.visit,
      revision: firstMessageRevision(),
    }),
    ({ ready }) => {
      const message = ready ? takeFirstMessage() : null;
      if (!message) return;
      if (message.permissionLevel) chat.setPermission(message.permissionLevel);
      if (message.folders) setStagedFolders(message.folders);
      const { stream } = chat;
      // After this flush, in which the stream lets go of the thread before.
      queueMicrotask(() => {
        const draft = chat.draftKey();
        if (message.unsent) return returnDraft(draft, message.text);
        void stream
          .send(message.text, message.attachmentIds, {
            command: message.command ?? null,
            model: message.model,
          })
          .then((sent) => {
            if (!sent) returnDraft(draft, message.text, message.attachments);
          });
      });
    },
  );

  // The relock timer shut the thread on screen: offer it back. A lock the operator asked
  // for is left alone, and the page has its own Unlock button.
  createEffect(
    () => ({
      unlocked: privateUnlocked(),
      byOperator: lockedByOperator(),
    }),
    ({ unlocked, byOperator }, prev) => {
      if (!prev?.unlocked || unlocked) return;
      // After the flush, since the lock takes a pass more to reach an unfiled thread.
      onFlush(() => {
        const at = navigator.pathname();
        void chat.checkFiling().then(() => {
          if (byOperator || navigator.pathname() !== at) return;
          if (view().kind === "locked") void requestPin("unlock");
        });
      });
    },
  );
  // A window in the background can have missed both the lock and the move.
  onSettled(() => {
    const onFocus = () => void chat.checkFiling();
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  });

  createEffect(
    () => {
      const now = view();
      const revealed = now.kind === "thread" ? titleReveals[now.id] : undefined;
      return viewTitle(now, {
        title: revealed ?? chat.title(),
        filing: chat.filing(),
      });
    },
    (title) => {
      setThreadTitle(title);
    },
  );
  onCleanup(() => setThreadTitle(null));
}
