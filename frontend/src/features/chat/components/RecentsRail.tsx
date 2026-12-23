import {
  createEffect,
  createMemo,
  createSignal,
  onSettled,
  Show,
} from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  ensureUnlocked,
  lockPrivate,
  privateUnlocked,
} from "~/features/private";
import {
  ContextMenu,
  Icon,
  ListGroupHeader,
  StatusBar,
  StatusCell,
  StatusField,
  Tooltip,
  createContextMenu,
  errorText,
  toast,
  type MenuItem,
} from "~/ui";
import { isMac, useKeymap } from "~/lib/keymap";
import { isUnread, useNotifications } from "~/lib/stores/notifications";
import {
  activeProjectId,
  isUnscoped,
  projectsError,
  projectsFailed,
  projectsListing,
  refreshProjects,
  type Project,
} from "~/lib/stores/projects";
import {
  setStagedProjectId,
  stagedProjectId,
} from "~/lib/stores/stagedProject";
import {
  closeThread,
  isPinned,
  mainChat,
  newThread,
  openThread,
  refreshSessions,
  setConversationPrivate,
  togglePin,
  useChatSessions,
  useChatSessionsError,
  useChatSessionsFailed,
} from "../data";
import { useThreadRoute, useThreadView } from "../useThreadRoute";
import {
  deleteConversationFlow,
  retitleConversation,
} from "../conversationActions";
import { refreshUploads } from "~/features/uploads/data";
import { couldnt } from "../couldnt";
import { projectMenu } from "../railProjectMenu";
import { folderStatus, projectsInScope } from "../railProjects";
import { railActivity } from "../runState";
import { useRailReveal } from "../useRailReveal";
import { createRenameConversation } from "./RenameConversationModal";
import { directoryLabel, useAddDirectory } from "../addDirectory";
import { usePoll } from "~/lib/usePoll";
import type { ChatActivity } from "../model";
import { TURN_LOCK_HINT } from "../turnLock";
import { withRow, type WorkspaceDirectory } from "../sessionGroups";
import { CollapsedThreads } from "./CollapsedThreads";
import { SessionList, type ListFailure } from "./SessionList";

/** A run in a thread the operator left ends with nothing telling this client, so poll. */
const ACTIVITY_POLL_MS = 3000;

/** The thread list that is the nav rail's body. It is mounted on every route, so it also
 *  carries the thread route, and no chat wiring leaks into the shell. */
export function RecentsRail(props: {
  /** Supplied by the shell: the project scope is app-wide, not chat's. */
  filter?: JSX.Element;
  /** Draws the strip of state squares (`CollapsedThreads`) in place of the list. */
  collapsed?: boolean;
  /** Whether something the shell drew, such as the splash, still covers the rail. */
  covered?: boolean;
  /** Asks the shell to expand the rail, for an act that needs the full list. */
  onExpand?: () => void;
  /** A thread was picked or started here, even the one already on screen. */
  onChosen?: () => void;
}): JSX.Element {
  const choose = (id: string) => {
    openThread(id);
    props.onChosen?.();
  };
  const start = (options?: { projectId?: string; private?: boolean }) => {
    newThread(options);
    props.onChosen?.();
  };
  const sessions = useChatSessions();
  const sessionsFailed = useChatSessionsFailed();
  const sessionsError = useChatSessionsError();
  const { currentId, stream } = mainChat();
  useThreadRoute();
  const view = useThreadView();
  const addDirectory = useAddDirectory();

  /** The list plus an echo of this client's own run: the refresh at turn start races the
   *  backend recording it, and the poll below only runs once a row shows activity. */
  const rows = createMemo(() => {
    const list = sessions();
    const id = currentId();
    if (!list || !id || !stream.sending()) return list;
    const awaitingKind = stream.awaitingKind() ?? undefined;
    const echo: ChatActivity = awaitingKind
      ? "awaiting_input"
      : stream.runQueue()
        ? "queued"
        : "running";
    return list.map((s) =>
      s.id === id ? { ...s, activity: echo, awaitingKind } : s,
    );
  });

  /** Undefined while loading. A failed first read is no projects, so the threads without
   *  one still show, under the error. */
  const visible = createMemo((): Project[] | undefined => {
    const listing = projectsListing();
    if (!listing) return projectsFailed() ? [] : undefined;
    return projectsInScope(listing.projects, {
      all: isUnscoped(),
      activeId: activeProjectId(),
      stagedId: stagedProjectId(),
    });
  });

  const directories = createMemo(
    (): readonly WorkspaceDirectory[] | undefined =>
      visible()?.map((p) => ({ id: p.id, label: directoryLabel(p) })),
  );

  const byId = createMemo(
    () => new Map((visible() ?? []).map((p) => [p.id, p])),
  );

  /** `rows` without the threads of an archived project, which "All projects" still sends. */
  const listed = createMemo(() => {
    const list = rows();
    const dirs = directories();
    return list && dirs ? withRow(list, dirs) : list;
  });

  /** A first read that failed. Later ones leave the last good list up. */
  const failure = createMemo((): ListFailure | undefined => {
    if (!sessions() && sessionsFailed())
      return {
        message: "Couldn't load your threads",
        hint: errorText(sessionsError()),
        onRetry: refreshSessions,
      };
    if (!projectsListing() && projectsFailed())
      return {
        message: "Couldn't load your projects",
        hint: errorText(projectsError()),
        onRetry: refreshProjects,
      };
    return undefined;
  });

  // Read off `rows`, so the echo opens the poll too and the poll can then clear it.
  const anyActive = createMemo(
    () => rows()?.some((s) => railActivity(s).activity) ?? false,
  );
  usePoll(refreshSessions, ACTIVITY_POLL_MS, {
    while: anyActive,
    visibleOnly: true,
  });

  // Another window can archive, delete or switch projects, and nothing tells this one.
  onSettled(() => {
    const onFocus = (): void => refreshProjects();
    window.addEventListener("focus", onFocus);
    return () => window.removeEventListener("focus", onFocus);
  });

  // A project that leaves the listing, archived or deleted wherever, can take no new thread.
  // One staged a moment ago is not in it yet, so what counts is that it was.
  createEffect(
    () => ({
      listed: new Set(projectsListing()?.projects.map((p) => p.id)),
      staged: stagedProjectId(),
    }),
    ({ listed: now, staged }, was) => {
      if (staged && was?.listed.has(staged) && !now.has(staged))
        setStagedProjectId(undefined);
    },
  );

  // The backend answers for one project scope at a time.
  createEffect(
    () => (isUnscoped() ? "all" : activeProjectId()),
    () => refreshSessions(),
    { defer: true },
  );

  // Private items are listed only while unlocked, so a lock change re-reads both lists.
  const unlocked = createMemo(() => privateUnlocked());
  createEffect(
    () => unlocked(),
    () => {
      refreshSessions();
      refreshUploads();
    },
    { defer: true },
  );

  /** Whether the list was read since the area opened; until then it holds no private
   *  threads, which is not the same as there being none. */
  const privateRead = createMemo<{ open: boolean; at: unknown; read: boolean }>(
    (was) => {
      const open = unlocked();
      const list = sessions();
      if (!was) return { open, at: undefined, read: open && !!list };
      if (open !== was.open) return { open, at: list, read: false };
      return { ...was, read: open && (was.read || list !== was.at) };
    },
  );

  // One menu for every row, so the list doesn't mount a portal and listeners per thread.
  const threadMenu = createContextMenu();

  // The menu goes with its row: a lock or a delete elsewhere takes the thread away.
  createEffect(
    () => {
      const key = threadMenu.openKey();
      return key !== null && rows()?.every((s) => s.id !== key) === true;
    },
    (gone) => {
      if (gone) threadMenu.close();
    },
  );

  const rename = createRenameConversation();

  /** Only actions that work by id: copy, fork and compact need messages the rail lacks. */
  const threadActions = (): MenuItem[] => {
    const id = threadMenu.openKey();
    if (!id) return [];
    // Read once and closed over: these run after the menu has closed.
    const staticRow = rows()?.find((s) => s.id === id);
    const title = staticRow?.title ?? "";
    const pinned = isPinned(id);
    return [
      {
        label: pinned ? "Unpin thread" : "Pin thread",
        icon: "pin",
        onSelect: () => togglePin(id),
      },
      {
        label: "Rename thread",
        icon: "edit",
        onSelect: () => rename.open({ id, title }),
      },
      {
        label: "Regenerate title",
        icon: "refresh",
        onSelect: () => void retitleConversation(id),
      },
      {
        label: staticRow?.private ? "Remove from Private" : "Move to Private",
        icon: "lock",
        onSelect: () => {
          void setConversationPrivate(id, !staticRow?.private).catch(
            (err: unknown) => toast.error(couldnt("move the thread", err)),
          );
        },
      },
      {
        label: "Delete thread",
        icon: "trash",
        danger: true,
        // Deleting under a live run would leave it generating into nothing.
        disabled: staticRow?.activity !== undefined,
        hint: TURN_LOCK_HINT,
        onSelect: () => {
          void deleteConversationFlow(id).then((deleted) => {
            if (deleted) closeThread(id);
          });
        },
      },
    ];
  };

  const [query, setQuery] = createSignal("");
  let searchField: HTMLInputElement | undefined;
  let list: HTMLDivElement | undefined;
  let strip: HTMLDivElement | undefined;
  /** What had focus when the search was asked for by its key. */
  let searchedFrom: Element | null = null;
  const focusSearch = () => {
    searchedFrom = document.activeElement;
    props.onExpand?.();
    // After the rail has expanded: a field inside a hidden column takes no focus.
    queueMicrotask(() => searchField?.focus());
  };
  /** Back to where the search was asked for, or to the rail itself while it is a dialog and
   *  covers that. */
  const leaveSearch = () => {
    setQuery("");
    searchField?.blur();
    const back = searchField?.closest("[role=dialog]") ?? searchedFrom;
    if (back instanceof HTMLElement && back.isConnected) back.focus();
    searchedFrom = null;
  };
  /** Steps through the rendered rows, so rows under a closed heading are skipped. */
  const step = (delta: 1 | -1) => {
    const ids = Array.from(
      list?.querySelectorAll<HTMLElement>("[data-row-id]") ?? [],
      (el) => el.dataset.rowId!,
    );
    if (ids.length === 0) return;
    const at = ids.indexOf(currentId() ?? "");
    const next =
      at === -1
        ? delta === 1
          ? 0
          : ids.length - 1
        : Math.min(ids.length - 1, Math.max(0, at + delta));
    // At either end this is the open thread, which is worth going to only from another page.
    if (ids[next] !== currentId() || view().kind === "elsewhere")
      openThread(ids[next]);
  };
  const roomOnScreen = () => view().kind === "thread" || view().kind === "new";
  // On a narrow window the open rail is a dialog, and these stay live in it.
  const surface = () => list;
  useKeymap(() => [
    { combo: "/", surface, run: focusSearch },
    // The room's own binding answers while it is up, and keeps the open thread's project.
    // Under the rail as a dialog that one is out of reach, and this is the rail's own "new".
    {
      combo: "mod+shift+o",
      surface,
      when: () =>
        !roomOnScreen() || list?.closest("[role=dialog]") instanceof Element,
      run: () => start(),
    },
    { combo: "mod+alt+arrowup", surface, run: () => step(-1) },
    { combo: "mod+alt+arrowdown", surface, run: () => step(1) },
  ]);

  const notifications = useNotifications();
  const unreadIds = createMemo(
    () =>
      new Set(
        notifications.items
          .filter((n) => isUnread(n) && n.conversationId)
          .map((n) => n.conversationId!),
      ),
  );

  useRailReveal({
    shown: () => (visible() && !props.covered ? rows() : undefined),
    unlocked,
    privateRead: () => privateRead().read,
    collapsed: () => props.collapsed ?? false,
    list: () => list,
    strip: () => strip,
  });

  return (
    <div class="flex min-h-0 flex-1 flex-col">
      <Show when={props.collapsed}>
        <CollapsedThreads
          ref={(el) => {
            strip = el;
          }}
          sessions={listed()}
          failure={failure()}
          currentId={currentId()}
          unread={(id) => unreadIds().has(id)}
          onSelect={openThread}
          onNew={() => newThread()}
          onSearch={focusSearch}
        />
      </Show>
      {/* Hidden rather than unmounted while collapsed: the thread shortcuts step
          through these rows, and the search keeps its query. */}
      <div class={props.collapsed ? "hidden" : "contents"}>
        <StatusBar
          variant="recede"
          edge="block"
          start={
            <StatusField
              ref={(el) => {
                searchField = el;
              }}
              leading="search"
              placeholder="Search"
              aria-label="Search threads"
              kbd="/"
              value={query()}
              onInput={setQuery}
              onEscape={leaveSearch}
            />
          }
          end={
            <>
              <Tooltip
                label={`New thread (${isMac() ? "⌘⇧O" : "Ctrl+Shift+O"})`}
                side="bottom"
                delay={600}
              >
                <StatusCell onClick={() => start()} class="px-3">
                  <Icon name="plus" size={16} />
                  new
                </StatusCell>
              </Tooltip>
              <Tooltip label="Add project" side="bottom" delay={600}>
                <StatusCell
                  aria-label="Add project"
                  disabled={addDirectory.busy()}
                  onClick={() => void addDirectory.add()}
                  class="px-3"
                >
                  <Icon name="library" size={16} />
                </StatusCell>
              </Tooltip>
            </>
          }
        />
        <ListGroupHeader
          variant="section"
          label="Recents"
          count={listed()?.length}
          aside={props.filter}
        />
        {/* No rule above the list (design §7): it would read as the first row's border. */}
        <div
          ref={(el) => {
            list = el;
          }}
          class="scrollbar-thin min-h-0 flex-1 overflow-y-auto"
        >
          <SessionList
            sessions={listed}
            failure={failure()}
            currentId={currentId()}
            menu={threadMenu}
            onSelect={choose}
            directories={directories()}
            status={(projectId) => {
              const project = byId().get(projectId);
              return project && folderStatus(project.repo);
            }}
            actions={(projectId) => {
              const project = byId().get(projectId);
              return project ? projectMenu(project, rows() ?? []) : [];
            }}
            onNewThread={(projectId) => start({ projectId })}
            stagedProjectId={
              currentId() === null ? (stagedProjectId() ?? null) : null
            }
            query={query}
            onClearQuery={() => setQuery("")}
            unread={(id) => unreadIds().has(id)}
            privateArea={{
              unlocked: privateUnlocked(),
              loading: !privateRead().read,
              failure: sessionsFailed()
                ? {
                    message: "Couldn't load your private threads",
                    hint: errorText(sessionsError()),
                    onRetry: refreshSessions,
                  }
                : undefined,
              onUnlock: () =>
                void ensureUnlocked().catch((err: unknown) =>
                  toast.error(couldnt("open the Private area", err)),
                ),
              onLock: () =>
                void lockPrivate().catch((err: unknown) =>
                  toast.error(couldnt("lock the Private area", err)),
                ),
              onNewThread: () => start({ private: true }),
            }}
          />
        </div>
      </div>
      <ContextMenu api={threadMenu} items={threadActions} />
      {rename.element}
    </div>
  );
}
