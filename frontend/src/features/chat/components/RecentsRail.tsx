import { createEffect, createMemo, createSignal, flush, Show } from "solid-js";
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
  confirmThen,
  createContextMenu,
  toast,
  type MenuItem,
} from "~/ui";
import { isMac, useKeymap } from "~/lib/keymap";
import { useNotifications } from "~/lib/stores/notifications";
import {
  activeProjectId,
  deleteProject,
  projectsFailed,
  projectsListing,
  updateProject,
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
  openThreadId,
  refreshSessions,
  setConversationPrivate,
  togglePin,
  useChatSessions,
} from "../data";
import { useThreadRoute, useThreadView } from "../useThreadRoute";
import {
  deleteConversationFlow,
  retitleConversation,
} from "../conversationActions";
import { refreshUploads } from "~/features/uploads/data";
import { railActivity } from "../runState";
import { createRenameConversation } from "./RenameConversationModal";
import { directoryLabel, useAddDirectory } from "../addDirectory";
import { usePoll } from "~/lib/usePoll";
import type { ChatActivity } from "../model";
import { TURN_LOCK_HINT } from "../turnLock";
import type { WorkspaceDirectory } from "../sessionGroups";
import { CollapsedThreads } from "./CollapsedThreads";
import { SessionList, type WorkspaceStatus } from "./SessionList";

/** A run in a thread the operator left ends with nothing telling this client, so poll. */
const ACTIVITY_POLL_MS = 3000;

/** The thread list that is the nav rail's body. It is mounted on every route, so it also
 *  carries the thread route, and no chat wiring leaks into the shell. */
export function RecentsRail(props: {
  /** Supplied by the shell: the project scope is app-wide, not chat's. */
  filter?: JSX.Element;
  /** Folds the list to the strip of state squares (`CollapsedThreads`). */
  collapsed?: boolean;
  /** Asks the shell to unfold the rail, for an act that needs the full list. */
  onExpand?: () => void;
}): JSX.Element {
  const sessions = useChatSessions();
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

  /** Undefined while loading. Scoped like the backend's conversation listing, so no heading
   *  has its threads filtered away. */
  const visible = createMemo((): Project[] | undefined => {
    const dto = projectsListing();
    // A failed read is an empty list, or the rail would stay on LOADING forever.
    if (!dto) return projectsFailed() ? [] : undefined;
    const active = activeProjectId();
    return active ? dto.projects.filter((p) => p.id === active) : dto.projects;
  });

  const directories = createMemo(
    (): readonly WorkspaceDirectory[] | undefined =>
      visible()?.map((p) => ({ id: p.id, label: directoryLabel(p) })),
  );

  const byId = createMemo(
    () => new Map((visible() ?? []).map((p) => [p.id, p])),
  );
  const status = (projectId: string): WorkspaceStatus | undefined => {
    const repo = byId().get(projectId)?.repo;
    if (!repo) return undefined;
    if (!repo.isGitRepo) return { notARepo: true };
    return repo.uncommittedChanges
      ? { uncommitted: repo.uncommittedChanges }
      : undefined;
  };

  // Read off `rows`, so the echo opens the poll too and the poll can then clear it.
  const anyActive = createMemo(
    () => rows()?.some((s) => railActivity(s).activity) ?? false,
  );
  usePoll(refreshSessions, ACTIVITY_POLL_MS, {
    while: anyActive,
    visibleOnly: true,
  });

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

  // One menu for every row, so the list doesn't mount a portal and listeners per thread.
  const threadMenu = createContextMenu();

  // Captured on select: the menu closes first, so its open key is null at dialog time.
  const [renameTarget, setRenameTarget] = createSignal<{
    id: string;
    title: string;
  } | null>(null);
  const rename = createRenameConversation({
    conversationId: () => renameTarget()?.id ?? null,
    currentTitle: () => renameTarget()?.title,
  });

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
        label: "Rename conversation",
        icon: "edit",
        onSelect: () => {
          setRenameTarget({ id, title });
          flush();
          rename.open();
        },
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
          void setConversationPrivate(id, !staticRow?.private).catch(() =>
            toast.error("Couldn't move the chat."),
          );
        },
      },
      {
        label: "Delete conversation",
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

  const actions = (projectId: string): MenuItem[] => {
    const project = byId().get(projectId);
    const name = project?.name ?? "this directory";
    return [
      {
        label: "Archive directory",
        icon: "archive",
        onSelect: () => void archive(projectId, name),
      },
      {
        label: "Delete directory",
        icon: "trash",
        danger: true,
        onSelect: () => void remove(projectId, name),
      },
    ];
  };

  /** Archiving hides the directory and its threads, which return with it. */
  const archive = async (projectId: string, name: string) => {
    const held = rows()?.filter((s) => s.projectId === projectId).length ?? 0;
    await confirmThen({
      title: `Archive ${name}?`,
      detail: held
        ? `Its ${held} thread${held === 1 ? "" : "s"} leave the rail with it. Nothing is deleted — adding the directory again brings both back.`
        : "It leaves the rail. Adding the directory again brings it back.",
      confirmLabel: "Archive",
      tone: "alert",
      run: async () => {
        await updateProject(projectId, { archived: true });
        if (stagedProjectId() === projectId) setStagedProjectId(undefined);
        // Leaving an archived thread open would strand it with no row in the rail.
        const open = openThreadId();
        if (open && rows()?.find((s) => s.id === open)?.projectId === projectId)
          closeThread(open);
      },
      failure: (err) =>
        (err as { detail?: string })?.detail ??
        "Couldn't archive that directory",
    });
  };

  /** Unlike archiving, deleting keeps the threads and unfiles them. */
  const remove = async (projectId: string, name: string) => {
    await confirmThen({
      title: `Delete ${name}?`,
      detail:
        "The directory on disk is untouched. Its threads are kept, with no project.",
      confirmLabel: "Delete",
      tone: "alert",
      run: async () => {
        await deleteProject(projectId);
        if (stagedProjectId() === projectId) setStagedProjectId(undefined);
        refreshSessions();
      },
      failure: (err) =>
        (err as { detail?: string })?.detail ??
        "Couldn't delete that directory",
    });
  };

  const [query, setQuery] = createSignal("");
  let searchField: HTMLInputElement | undefined;
  let list: HTMLDivElement | undefined;
  const focusSearch = () => {
    props.onExpand?.();
    // After the unfold has rendered: a field inside a hidden column takes no focus.
    queueMicrotask(() => searchField?.focus());
  };
  /** Steps through the rendered rows, so collapsed ones are skipped. */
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
  useKeymap(() => [
    { combo: "/", run: focusSearch },
    // The room's own binding answers while it is up, and keeps the open thread's project.
    {
      combo: "mod+shift+o",
      when: () => !roomOnScreen(),
      run: () => newThread(),
    },
    { combo: "mod+alt+arrowup", run: () => step(-1) },
    { combo: "mod+alt+arrowdown", run: () => step(1) },
  ]);

  const count = () => rows()?.length ?? 0;

  const notifications = useNotifications();
  const unreadIds = createMemo(
    () =>
      new Set(
        notifications.items
          .filter((n) => !n.readAt && n.conversationId)
          .map((n) => n.conversationId!),
      ),
  );

  return (
    <div class="flex min-h-0 flex-1 flex-col">
      <Show when={props.collapsed}>
        <CollapsedThreads
          sessions={rows()}
          currentId={currentId()}
          unread={(id) => unreadIds().has(id)}
          onSelect={openThread}
          onNew={() => newThread()}
          onSearch={focusSearch}
        />
      </Show>
      {/* Hidden rather than unmounted while folded: the thread shortcuts step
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
              onEscape={() => {
                setQuery("");
                searchField?.blur();
              }}
            />
          }
          end={
            <>
              <Tooltip
                label={`New thread (${isMac() ? "⌘⇧O" : "Ctrl+Shift+O"})`}
                side="bottom"
                delay={600}
              >
                <StatusCell onClick={() => newThread()} class="px-3">
                  <Icon name="plus" size={16} />
                  new
                </StatusCell>
              </Tooltip>
              <Tooltip label="Add directory" side="bottom" delay={600}>
                <StatusCell
                  aria-label="Add directory"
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
          count={count()}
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
            sessions={rows}
            currentId={currentId()}
            menu={threadMenu}
            onSelect={openThread}
            directories={directories()}
            status={status}
            actions={actions}
            onNewThread={(projectId) => newThread({ projectId })}
            stagedProjectId={
              currentId() === null ? (stagedProjectId() ?? null) : null
            }
            query={query}
            unread={(id) => unreadIds().has(id)}
            privateArea={{
              unlocked: privateUnlocked(),
              onUnlock: () =>
                void ensureUnlocked().catch(() =>
                  toast.error("Couldn't open private threads."),
                ),
              onLock: () =>
                void lockPrivate().catch(() =>
                  toast.error("Couldn't lock private threads."),
                ),
              onNewThread: () => newThread({ private: true }),
            }}
          />
        </div>
      </div>
      <ContextMenu api={threadMenu} items={threadActions} />
      {rename.element}
    </div>
  );
}
