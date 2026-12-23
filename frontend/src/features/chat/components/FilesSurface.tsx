import {
  createEffect,
  createMemo,
  createSignal,
  onSettled,
  refresh,
  Show,
} from "solid-js";
import type { JSX } from "@solidjs/web";
import { api } from "~/lib/api";
import { createSettled } from "~/lib/settled";
import { Button, CodeBlock, EmptyState, Resource, Text } from "~/ui";
import type { BranchState, FileChange } from "../data";
import {
  fetchWorktreeFiles,
  fetchWorktreeFileText,
  worktreeFilePath,
  type WorktreeFileText,
  type WorktreeListing,
} from "../data/worktreeFiles";
import { extensionOf } from "../viewport/viewItems";
import { createDownloadSlot } from "../viewport/downloadRegistry";
import { PaneToolbar } from "./PaneFrame";
import { WorktreeFileTree } from "./WorktreeFileTree";

const NO_LISTING: WorktreeListing = {
  root: "project",
  paths: [],
  truncated: false,
};
const NO_TEXT: WorktreeFileText = {
  text: "",
  truncated: false,
  unreadable: false,
};

/** Below this the tree and a file cannot share a row, so the pane shows one at a
 *  time. `w-56` of tree against a 320px pane leaves ~96px for the file.
 *
 *  Measured rather than a container class, because the width decides behaviour and
 *  not only layout: whether a file is auto-selected, and whether picking one replaces
 *  the tree. CSS can hide a box; it cannot tell the effect below which arm is on. */
const SIDE_BY_SIDE = 560;

/**
 * The thread's worktree as it is now, from the listing the composer's `@` picker reads. The
 * View's Code tab is the one that compares captured versions. A row's change mark is the
 * backend's, from `BranchState.files`, joined by path.
 *
 * Below `SIDE_BY_SIDE`, picking a file replaces the list and a back control returns to it.
 */
export function FilesSurface(props: {
  /** The thread's branch — the source of both the ids to read by and the change marks. */
  branch: () => BranchState | null | undefined;
  fontStep?: number;
  softWrap?: boolean;
}): JSX.Element {
  // The backend commits the worktree before it reads the diff, so `lastCommitAt` says when
  // these files last changed.
  const key = createMemo(() => {
    const b = props.branch();
    if (!b) return undefined;
    return [
      b.projectId,
      b.conversationId,
      b.lastCommitAt ?? "",
      b.filesChanged,
    ] as const;
  });

  const listing = createMemo<WorktreeListing>(() => {
    const k = key();
    return k ? fetchWorktreeFiles(k[0], k[1]) : NO_LISTING;
  });
  const listed = createSettled(listing);
  // The open file too: the operator may have changed it in their own editor.
  const reread = (): void => {
    void refresh(listing);
    void refresh(text);
  };

  const changes = createMemo(() => {
    const rows = props.branch()?.files ?? [];
    return new Map<string, FileChange>(rows.map((f) => [f.path, f]));
  });

  const [selectedPath, setSelectedPath] = createSignal<string | null>(null);
  const [editedOnly, setEditedOnly] = createSignal(false);
  const [width, setWidth] = createSignal(0);
  const sideBySide = (): boolean => width() >= SIDE_BY_SIDE;

  // Opens the first changed file, or the first. Only side by side: narrow, an empty selection
  // is the tree, and this would undo the back control.
  createEffect(
    () => ({
      wide: sideBySide(),
      rows: listed.value(),
      picked: selectedPath(),
    }),
    ({ wide, rows, picked }) => {
      if (!wide || !rows || rows.paths.length === 0) return;
      if (picked !== null) return;
      const edited = rows.paths.find((p) => changes().has(p));
      setSelectedPath(edited ?? rows.paths[0]);
    },
  );

  // A re-read of the same thread keeps the file being read. Deferred, or it would clear the
  // default picked above on mount.
  createEffect(
    () => props.branch()?.conversationId,
    () => {
      setSelectedPath(null);
    },
    { defer: true },
  );

  const fileKey = createMemo(() => {
    const b = props.branch();
    const path = selectedPath();
    return b && path
      ? ([b.projectId, b.conversationId, path, b.lastCommitAt ?? ""] as const)
      : undefined;
  });

  const text = createMemo<WorktreeFileText>(() => {
    const k = fileKey();
    return k ? fetchWorktreeFileText(k[0], k[1], k[2]) : NO_TEXT;
  });

  const armDownload = createDownloadSlot("files");
  createEffect(
    () => ({ b: props.branch(), path: selectedPath() }),
    ({ b, path }) => {
      if (!b || !path) {
        armDownload(null);
        return;
      }
      armDownload({
        name: path.split("/").pop() ?? path,
        getBlob: () =>
          api.getBlob(worktreeFilePath(b.projectId, b.conversationId, path)),
      });
    },
  );

  const tree = (inline: boolean): JSX.Element => (
    <WorktreeFileTree
      listing={listing}
      onRetry={reread}
      selectedPath={selectedPath()}
      onSelectPath={setSelectedPath}
      changes={changes()}
      editedOnly={editedOnly()}
      inline={inline}
    />
  );

  const viewer = (): JSX.Element => (
    <div class="flex min-h-0 min-w-0 flex-1 flex-col">
      <Show when={!sideBySide()}>
        <div class="flex shrink-0 items-center gap-2 px-3 py-1.5">
          <Button
            variant="ghost"
            size="sm"
            leading="chevron-left"
            onClick={() => setSelectedPath(null)}
          >
            Files
          </Button>
          <Text variant="micro" tone="dim" class="min-w-0 truncate">
            {selectedPath()}
          </Text>
        </div>
      </Show>
      <div class="min-h-0 flex-1 overflow-auto">
        <Resource
          data={text}
          loadingLabel="Loading file"
          errorMessage="Couldn't load this file"
          onRetry={() => void refresh(text)}
        >
          {(file) => (
            <>
              <Show
                when={!file().unreadable}
                fallback={
                  // The listing and the read disagree by design — git lists a symlink
                  // pointing out of the tree and the containment check refuses to open it.
                  // Said in a sentence rather than left as a spinner.
                  <div class="px-3 py-2">
                    <Text variant="caption" tone="dim">
                      This file is in the listing but cannot be opened from
                      here.
                    </Text>
                  </div>
                }
              >
                <CodeBlock
                  code={file().text}
                  lang={extensionOf(selectedPath()) ?? undefined}
                  fontStep={props.fontStep}
                  softWrap={props.softWrap}
                />
              </Show>
              <Show when={file().truncated}>
                {/* The backend cut the file at its ceiling and said so in a header. A
                    viewer showing the first part of a file has to repeat that, or it
                    reads as the whole file. */}
                <div class="px-3 py-2">
                  <Text variant="caption" tone="dim">
                    This file is longer than the viewer will load.
                  </Text>
                </div>
              </Show>
            </>
          )}
        </Resource>
      </div>
    </div>
  );

  let rootEl: HTMLDivElement | undefined;
  onSettled(() => {
    const el = rootEl;
    if (!el) return;
    setWidth(el.clientWidth);
    const observer = new ResizeObserver(() => setWidth(el.clientWidth));
    observer.observe(el);
    // A surface is closed and reopened as often as the operator likes, and an
    // observer left running holds its detached element for the life of the tab.
    return () => observer.disconnect();
  });

  return (
    <div ref={rootEl} class="flex h-full min-h-0 flex-col">
      <Show
        when={props.branch()}
        fallback={
          <EmptyState
            icon="file"
            message="No worktree yet"
            hint="A worktree thread's files appear here once it has a branch to work on."
          />
        }
      >
        {/* The name is the pane frame's; these are controls over this surface's
            own state rather than figures about it, lent to the frame's header
            instead of spending a row of their own. */}
        <PaneToolbar>
          <Button
            variant="ghost"
            size="sm"
            active={editedOnly()}
            aria-pressed={editedOnly() ? "true" : "false"}
            onClick={() => setEditedOnly(!editedOnly())}
          >
            Edited only
          </Button>
          {/* The tree re-reads when the branch tip moves, which covers the agent's own
              edits. This is for the other writer: the operator, in their editor. */}
          <Button
            variant="ghost"
            size="sm"
            leading="refresh"
            onClick={reread}
            aria-label="Read the project's files again"
          />
        </PaneToolbar>
        <div class="flex min-h-0 flex-1">
          <Show
            when={sideBySide()}
            fallback={
              <Show when={selectedPath() !== null} fallback={tree(false)}>
                {viewer()}
              </Show>
            }
          >
            {tree(true)}
            {viewer()}
          </Show>
        </div>
      </Show>
    </div>
  );
}
