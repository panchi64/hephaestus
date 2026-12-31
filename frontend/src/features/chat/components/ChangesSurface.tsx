import { createEffect, createMemo, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, EmptyState } from "~/ui";
import type { BranchState, ThreadChanges } from "../data";
import { isGenerated, isLargeDiff } from "../fileChanges";
import { BranchActions, BranchChanges } from "./BranchChanges";
import { createOpenFiles } from "./ChangeFileRow";
import { PaneToolbar } from "./PaneFrame";
import { ProjectChangesList } from "./ProjectChangesList";
import { SurfaceBody } from "./surfaceChrome";

/**
 * Everything the thread changed, in one list: the edits it made in the operator's own
 * folders, which can be put back, and its worktree's branch, which can be merged or
 * discarded. A thread may have either, both or neither.
 */
export function ChangesSurface(props: {
  conversationId: () => string | null;
  changes: () => ThreadChanges | null | undefined;
  branch: () => BranchState | null | undefined;
  onChanged: () => void;
  speaker: string;
  fontStep?: number;
  softWrap?: boolean;
}): JSX.Element {
  const projects = () => props.changes()?.projects ?? [];
  const inFolders = createOpenFiles();
  const onBranch = createOpenFiles();
  createEffect(
    () => props.conversationId(),
    () => {
      inFolders.set([]);
      onBranch.set([]);
    },
    { defer: true },
  );

  const folderFiles = createMemo(() => projects().flatMap((p) => p.files));
  const branchFiles = createMemo(() => props.branch()?.files ?? []);
  // Asked of the files there are: a merge takes files away and leaves their keys behind.
  const anyOpen = (): boolean =>
    folderFiles().some((file) => inFolders.has(file.id)) ||
    branchFiles().some((file) => onBranch.has(file.path));
  const openAll = (): void => {
    const small = {
      folder: folderFiles().filter((file) => !isGenerated(file.path)),
      branch: branchFiles().filter((file) => !isLargeDiff(file)),
    };
    // Where every diff is large, the operator still asked for them.
    const all = small.folder.length + small.branch.length === 0;
    inFolders.set((all ? folderFiles() : small.folder).map((file) => file.id));
    onBranch.set((all ? branchFiles() : small.branch).map((file) => file.path));
  };

  return (
    <div class="flex h-full min-h-0 flex-col">
      <Show when={folderFiles().length + branchFiles().length > 1}>
        <PaneToolbar>
          <Button
            variant="ghost"
            size="sm"
            onClick={() => {
              if (!anyOpen()) {
                openAll();
                return;
              }
              inFolders.set([]);
              onBranch.set([]);
            }}
          >
            {anyOpen() ? "Collapse all" : "Expand all"}
          </Button>
        </PaneToolbar>
      </Show>
      <div class="min-h-0 flex-1">
        <SurfaceBody flush gap={4}>
          <Show when={projects().length > 0 && props.conversationId()}>
            {(id) => (
              <ProjectChangesList
                conversationId={id()}
                projects={projects()}
                open={inFolders}
                onChanged={props.onChanged}
                fontStep={props.fontStep}
                softWrap={props.softWrap}
              />
            )}
          </Show>
          <Show when={props.branch()}>
            {(branch) => (
              <BranchChanges
                branch={branch()}
                open={onBranch}
                speaker={props.speaker}
                fontStep={props.fontStep}
                softWrap={props.softWrap}
              />
            )}
          </Show>
          <Show when={!props.branch() && projects().length === 0}>
            <EmptyState
              icon="diff"
              message="No changes yet"
              hint={`Files ${props.speaker} changes in this thread appear here.`}
            />
          </Show>
        </SurfaceBody>
      </div>
      <Show when={props.branch()}>
        {(branch) => (
          <BranchActions
            branch={branch()}
            speaker={props.speaker}
            onChanged={props.onChanged}
          />
        )}
      </Show>
    </div>
  );
}
