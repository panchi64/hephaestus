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
import { PathLabel } from "./surfaceChrome";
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

/** `@xl`: below it the tree and a file show one at a time. Measured, not a container class,
 *  because it also decides behaviour, such as whether a file is auto-selected. */
const SIDE_BY_SIDE = 576;

/** The worktree as it is now; the View's Code tab is what compares captured versions.
 *  A row's change mark is joined by path from `BranchState.files`. */
export function FilesSurface(props: {
  /** The ids to read by, and the change marks. */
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
            class="shrink-0"
            onClick={() => setSelectedPath(null)}
          >
            Files
          </Button>
          <PathLabel path={selectedPath() ?? ""} class="flex-1" />
        </div>
      </Show>
      <div class="scrollbar-thin min-h-0 flex-1 overflow-auto">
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
                  // git lists a symlink pointing out of the tree, and the containment
                  // check refuses to open it.
                  <div class="px-3 py-2">
                    <Text variant="caption" tone="dim">
                      This file is in the listing but cannot be opened from
                      here.
                    </Text>
                  </div>
                }
              >
                <CodeBlock
                  class="scrollbar-thin"
                  code={file().text}
                  lang={extensionOf(selectedPath()) ?? undefined}
                  fontStep={props.fontStep}
                  softWrap={props.softWrap}
                />
              </Show>
              <Show when={file().truncated}>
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
