import { For, Show, createEffect, createMemo, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Disclosure,
  EmptyState,
  ErrorState,
  Icon,
  ListGroupHeader,
  LoadingText,
  Menu,
  REVEAL_ON_GROUP_HOVER,
  Text,
  Tooltip,
  cx,
  type ContextMenuApi,
  type ErrorStateProps,
  type MenuItem,
  type TextTone,
} from "~/ui";
import { plural } from "~/lib/format";
import { createListView } from "~/lib/list";
import type { ChatSummary } from "../model";
import {
  orderSessions,
  pinnedIds,
  setWorkspaceOpen,
  workspaceOpen,
} from "../data";
import type { FolderStatus } from "../railProjects";
import {
  groupSessions,
  splitPrivate,
  type DirectoryGroup,
  type RecencyGroup,
  type SessionGroup,
  type WorkspaceDirectory,
} from "../sessionGroups";
import { PrivateSection, type PrivateSectionProps } from "./PrivateSection";
import { SessionRows } from "./SessionRows";

/** A read the list couldn't do without, and how to try it again. */
export type ListFailure = Pick<ErrorStateProps, "hint"> &
  Required<Pick<ErrorStateProps, "message" | "onRetry">>;

export interface SessionListProps {
  /** Undefined while loading. */
  sessions: () => ChatSummary[] | undefined;
  /** Shown above whatever did load. */
  failure?: ListFailure;
  currentId: string | null;
  /** The rail's one menu instance, shared by every row. */
  menu: ContextMenuApi;
  onSelect: (id: string) => void;
  /** The projects threads file under, or undefined while the listing is loading. That is
   *  not the same as empty: a thread whose project isn't listed is left out (see
   *  `groupSessions`), so an empty list would blank the rail for the width of a fetch. */
  directories: readonly WorkspaceDirectory[] | undefined;
  /** What each project's heading reports about its folder, by project id. */
  status?: (projectId: string) => FolderStatus | undefined;
  /** Start a thread in this project, or in none. */
  onNewThread: (projectId?: string) => void;
  /** The per-project menu, built by the caller. */
  actions?: (projectId: string) => MenuItem[];
  /** The project a staged (not yet sent) thread will be filed under. Its heading opens and
   *  takes the selected paint, so a click in the rail is answered in the rail. */
  stagedProjectId?: string | null;
  /** What the rail's search cell holds. */
  query: () => string;
  onClearQuery: () => void;
  /** Whether a thread has something the operator has not seen. */
  unread?: (id: string) => boolean;
  /** The Private area's lock and controls. Its threads are drawn only in its own section,
   *  last; omitted, they are not drawn at all. */
  privateArea?: Pick<
    PrivateSectionProps,
    "unlocked" | "loading" | "failure" | "onUnlock" | "onLock" | "onNewThread"
  >;
}

/** The rail's thread list: searchable, pinned threads first, the rest newest first.
 *
 *  A thread with a project files under that project's heading, which collapses, carries
 *  controls, and is there even with no threads, because it is where work starts. A thread
 *  with none files under a recency caption (`sessionGroups.ts`). A search opens every
 *  project with a match: a match the operator cannot see is the same as no match. */
export function SessionList(props: SessionListProps): JSX.Element {
  const view = createListView<ChatSummary>({
    source: () => props.sessions(),
    search: (s) => `${s.title} ${s.preview ?? ""} ${s.workspace ?? ""}`,
  });
  createEffect(
    () => props.query(),
    (q) => {
      view.setQuery(q);
    },
  );
  const split = createMemo(() => splitPrivate(view.items()));
  /** Undefined while the projects are still loading. */
  const grouped = createMemo(() => {
    const dirs = props.directories;
    if (!dirs) return undefined;
    const all = groupSessions(orderSessions(split().ordinary), {
      directories: dirs,
      pinned: pinnedIds(),
    });
    // To a search, a project with no match is a heading in the way of an answer.
    return {
      all,
      shown: view.isFiltered() ? all.filter((g) => g.sessions.length) : all,
    };
  });
  const groups = createMemo(() => grouped()?.shown ?? []);
  const groupKey = (g: SessionGroup): string => `${g.kind}:${g.id}`;
  const groupKeys = createMemo(() => groups().map(groupKey));
  const groupByKey = createMemo(
    () => new Map(groups().map((g) => [groupKey(g), g] as const)),
  );
  /** The project that opens itself when the operator has expressed no preference: the most
   *  recently touched. Read off the unfiltered run, or it would move as they type. */
  const leadId = createMemo(
    () => grouped()?.all.find((g) => g.kind === "directory")?.id,
  );
  const ready = () => props.sessions() !== undefined && grouped() !== undefined;

  /** What an empty list says. Nothing under an error, where "none" would be a guess, and
   *  nothing when a search matched only private threads. */
  const none = (): JSX.Element => (
    <Show when={!props.failure}>
      <Show
        when={view.isFiltered()}
        fallback={
          <EmptyState
            message="No threads"
            action={
              <Button size="sm" onClick={() => props.onNewThread()}>
                New thread
              </Button>
            }
          />
        }
      >
        <Show when={split().privateRows.length === 0}>
          <EmptyState
            message="No matches"
            action={
              <Button size="sm" onClick={() => props.onClearQuery()}>
                Clear search
              </Button>
            }
          />
        </Show>
      </Show>
    </Show>
  );

  return (
    <>
      <Show when={props.failure}>
        {(failure) => (
          <ErrorState
            message={failure().message}
            hint={failure().hint}
            onRetry={() => failure().onRetry()}
          />
        )}
      </Show>
      <Show
        when={ready()}
        fallback={
          <Show when={!props.failure}>
            <div class="p-3">
              <LoadingText />
            </div>
          </Show>
        }
      >
        <Show when={groups().length > 0} fallback={none()}>
          {/* Keyed by kind and id: each read regroups the list into new objects, and a
              reference-keyed list would remount every row on each one. The kind is part
              of the key, so only one of the two arms below ever renders for a section. */}
          <For each={groupKeys()}>
            {(key) => (
              <Show when={groupByKey().get(key)}>
                {(group) => {
                  const directory = () => {
                    const g = group();
                    return g.kind === "directory" ? g : undefined;
                  };
                  const recency = () => {
                    const g = group();
                    return g.kind === "recency" ? g : undefined;
                  };
                  return (
                    <div class="pb-1" data-section={key}>
                      <Show when={directory()}>
                        {(d) => (
                          <DirectorySection
                            group={d()}
                            currentId={props.currentId}
                            menu={props.menu}
                            forceOpen={view.isFiltered()}
                            lead={d().id === leadId()}
                            staged={d().projectId === props.stagedProjectId}
                            status={props.status?.(d().projectId)}
                            actions={props.actions?.(d().projectId)}
                            onNewThread={props.onNewThread}
                            onSelect={props.onSelect}
                            unread={props.unread}
                          />
                        )}
                      </Show>
                      <Show when={recency()}>
                        {(r) => (
                          <RecencySection
                            group={r()}
                            currentId={props.currentId}
                            menu={props.menu}
                            onSelect={props.onSelect}
                            unread={props.unread}
                          />
                        )}
                      </Show>
                    </div>
                  );
                }}
              </Show>
            )}
          </For>
        </Show>
        <Show when={props.privateArea}>
          {(area) => (
            <PrivateSection
              unlocked={area().unlocked}
              loading={area().loading}
              failure={area().failure}
              filtered={view.isFiltered()}
              onUnlock={area().onUnlock}
              onLock={area().onLock}
              onNewThread={area().onNewThread}
              sessions={split().privateRows}
              currentId={props.currentId}
              menu={props.menu}
              onSelect={props.onSelect}
              unread={props.unread}
            />
          )}
        </Show>
      </Show>
    </>
  );
}

/** A run of threads with no project, under a recency caption. It never collapses: a
 *  section's default is closed, which on `Today` would hide the list. */
function RecencySection(props: {
  group: RecencyGroup;
  currentId: string | null;
  menu: ContextMenuApi;
  onSelect: (id: string) => void;
  unread?: (id: string) => boolean;
}): JSX.Element {
  return (
    <>
      <ListGroupHeader
        variant="plate"
        label={props.group.label}
        count={props.group.sessions.length}
      />
      <SessionRows
        sessions={props.group.sessions}
        currentId={props.currentId}
        menu={props.menu}
        onSelect={props.onSelect}
        unread={props.unread}
      />
    </>
  );
}

/** A project's threads under a heading that collapses.
 *
 *  A chevron rather than the plus/minus the rail's areas use: the row carries a real plus
 *  meaning "start a thread here", which a plus marker would be confused with. */
function DirectorySection(props: {
  group: DirectoryGroup;
  currentId: string | null;
  menu: ContextMenuApi;
  forceOpen: boolean;
  /** The first project in the list, the most recently touched. */
  lead: boolean;
  staged: boolean;
  status?: FolderStatus;
  actions?: MenuItem[];
  onNewThread: (projectId?: string) => void;
  onSelect: (id: string) => void;
  unread?: (id: string) => boolean;
}): JSX.Element {
  // The operator's own open or close wins and outlives a reload. Untouched, a section is
  // open only where work is likeliest to continue: it holds the open thread, will take the
  // staged one, or leads.
  const stored = () => workspaceOpen(props.group.id);
  const holdsCurrent = () =>
    props.group.sessions.some((s) => s.id === props.currentId);
  const derived = createMemo(
    () => stored() ?? (holdsCurrent() || props.staged || props.lead),
  );
  // During a search the chevron moves this search, not the section's resting state, which
  // would only change once the query cleared.
  const [searchClosed, setSearchClosed] = createSignal(false);
  createEffect(
    () => props.forceOpen,
    () => {
      setSearchClosed(false);
    },
  );
  const open = createMemo(() =>
    props.forceOpen ? !searchClosed() : derived(),
  );
  const toggle = () =>
    props.forceOpen
      ? setSearchClosed((c) => !c)
      : setWorkspaceOpen(props.group.id, !derived());

  const label = () => props.group.label;

  return (
    <Disclosure
      label={label()}
      marker="chevron"
      open={open()}
      onToggle={toggle}
      labelNode={<WorkspaceLabel label={label()} />}
      // A staged thread has no row of its own yet, so the heading says where it will land.
      rowClass={cx(
        "heph-rail-heading hover:bg-raised",
        props.staged && "bg-raised",
      )}
      triggerClass="px-3 py-1.5"
      // The rows are the body: no top margin between them and the header.
      class=""
      trailing={
        <>
          <Show when={props.status}>
            {(status) => <FolderStatusMark status={status()} />}
          </Show>
          <Text variant="micro" tone="dim" class="ml-auto pl-2">
            {props.group.sessions.length}
          </Text>
        </>
      }
      actions={
        <>
          <Tooltip label={`New thread in ${label()}`} side="right">
            <Button
              variant="ghost"
              size="sm"
              leading="plus"
              aria-label={`New thread in ${label()}`}
              class="size-7 shrink-0"
              onClick={() => props.onNewThread(props.group.projectId)}
            />
          </Tooltip>
          <Show when={props.actions}>
            {(items) => (
              <Menu
                items={items()}
                trigger={
                  <Button
                    variant="ghost"
                    size="sm"
                    aria-label={`${label()} actions`}
                    // Quiet at rest: the plus is the one control this row is for.
                    class={cx("size-7 shrink-0", REVEAL_ON_GROUP_HOVER)}
                  >
                    <Icon name="more" size={14} />
                  </Button>
                }
              />
            )}
          </Show>
        </>
      }
    >
      <SessionRows
        sessions={props.group.sessions}
        currentId={props.currentId}
        menu={props.menu}
        onSelect={props.onSelect}
        unread={props.unread}
      />
    </Disclosure>
  );
}

/** `parent/name`. The parent gives way first: the name is what identifies the folder. */
function WorkspaceLabel(props: { label: string }): JSX.Element {
  // At the last separator, or `acme/web/frontend` would read as `acme/frontend`.
  const cut = createMemo(() => props.label.lastIndexOf("/"));
  const head = createMemo(() =>
    cut() > 0 ? props.label.slice(0, cut() + 1) : "",
  );
  const name = createMemo(() =>
    cut() > 0 ? props.label.slice(cut() + 1) : props.label,
  );
  return (
    <span class="flex min-w-0 items-baseline">
      <Show when={head()}>
        <Text variant="code" tone="dim" class="min-w-0 truncate">
          {head()}
        </Text>
      </Show>
      <Text variant="code" tone="bright" class="shrink-0">
        {name()}
      </Text>
    </span>
  );
}

function describeFolder(status: FolderStatus): {
  mark: string;
  tone: TextTone;
  tip: string;
} {
  switch (status.kind) {
    case "missing":
      return {
        mark: "missing",
        tone: "alert",
        tip: "This folder isn't there any more",
      };
    case "not-a-repo":
      return {
        mark: "no repo",
        tone: "dim",
        tip: "Not a git repository. A worktree needs one, and Talos offers to create it.",
      };
    case "uncommitted":
      return {
        mark: `±${status.changes}`,
        tone: "warn",
        tip: `${plural(status.changes, "uncommitted change")} here. Talos doesn't see them from a worktree.`,
      };
  }
}

/** What the heading says about the project's folder. */
function FolderStatusMark(props: { status: FolderStatus }): JSX.Element {
  const said = createMemo(() => describeFolder(props.status));
  return (
    <Tooltip side="right" label={said().tip}>
      <Text variant="micro" tone={said().tone} class="shrink-0 pl-2">
        {said().mark}
      </Text>
    </Tooltip>
  );
}
