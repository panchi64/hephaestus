import { createSignal, For, Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  confirm,
  DiffBar,
  DiffView,
  EmptyState,
  Text,
  toast,
} from "~/ui";
import { plural, relativeTime } from "~/lib/format";
import { refreshProjects } from "~/lib/stores/projects";
import { couldnt } from "../couldnt";
import {
  discardBranch,
  mergeBranch,
  type BranchState,
  type FileChange,
} from "../data";
import { threadToast, whileShown } from "../whileShown";
import { ChangedFiles } from "./ChangedFiles";
import type { OpenFiles } from "./ChangeFileRow";
import { ChangesSection } from "./ChangesSection";

/** What the thread's worktree holds that the operator's own copy doesn't. */
export function BranchChanges(props: {
  branch: BranchState;
  open: OpenFiles;
  speaker: string;
  fontStep?: number;
  softWrap?: boolean;
}): JSX.Element {
  const b = () => props.branch;
  return (
    <ChangesSection
      title="On this thread's branch"
      summary={
        <>
          <Text variant="caption" tone="dim">
            {plural(b().filesChanged, "file")} against {b().baseRef}
          </Text>
          <DiffBar added={b().insertions} removed={b().deletions} />
          <Show when={b().ahead}>
            {(ahead) => (
              <Text variant="caption" tone="dim">
                {plural(ahead(), "commit")}
              </Text>
            )}
          </Show>
          <Show when={b().behind}>
            {(behind) => (
              <Text variant="caption" tone="warn">
                {behind()} behind {b().baseRef}
              </Text>
            )}
          </Show>
          <Show when={b().lastCommitAt}>
            {(at) => (
              <Text variant="caption" tone="dim">
                Last commit {relativeTime(at())}
              </Text>
            )}
          </Show>
        </>
      }
    >
      <Show
        when={b().files.length > 0}
        fallback={
          <Show
            when={b().patch}
            fallback={
              <EmptyState
                icon="branch"
                message="Nothing changed yet"
                hint={`${props.speaker} has not written anything on this branch.`}
              />
            }
          >
            <DiffView
              flow
              diff={b().patch}
              fontStep={props.fontStep}
              softWrap={props.softWrap}
            />
          </Show>
        }
      >
        <ChangedFiles
          files={b().files}
          patch={b().patch}
          open={props.open}
          fontStep={props.fontStep}
          softWrap={props.softWrap}
        />
      </Show>
    </ChangesSection>
  );
}

/** What a merge does to each file, in its confirmation. */
function MergedFiles(props: { files: FileChange[] }): JSX.Element {
  const effect = (status: FileChange["status"]): string =>
    status === "added"
      ? "Create"
      : status === "deleted"
        ? "Delete"
        : "Overwrite";
  return (
    <Show when={props.files.length > 0}>
      <ul class="scrollbar-thin max-h-64 divide-y divide-line overflow-y-auto border border-line">
        <For each={props.files}>
          {(file) => (
            <li class="flex items-baseline gap-2 px-2 py-1">
              <Text
                variant="code"
                tone="bright"
                class="min-w-0 flex-1 break-all"
              >
                {file.path}
              </Text>
              <Text variant="meta" tone="dim">
                {effect(file.status)}
              </Text>
            </li>
          )}
        </For>
      </ul>
    </Show>
  );
}

/** The two ways a branch ends. Merge is the only action that writes the operator's checkout,
 *  so no agent tool can call it. */
export function BranchActions(props: {
  branch: BranchState;
  speaker: string;
  onChanged: () => void;
}): JSX.Element {
  const [busy, setBusy] = createSignal(false);

  const merge = async (b: BranchState): Promise<void> => {
    const ok = await confirm({
      title: `Merge ${plural(b.filesChanged, "file")} into ${b.baseRef}?`,
      detail:
        "This writes to your own copy of the project. The files below are overwritten with this branch's changes. If one conflicts with a change of yours, nothing is merged.",
      confirmLabel: "Merge",
      during: whileShown(b.conversationId),
      content: () => <MergedFiles files={b.files} />,
    });
    if (!ok) return;
    setBusy(true);
    try {
      await mergeBranch(b.conversationId);
      threadToast(b.conversationId).success(`Merged into ${b.baseRef}`);
      props.onChanged();
      // The project's uncommitted count and current branch just changed.
      refreshProjects();
    } catch (err) {
      // Git's conflict message verbatim: the operator resolves it.
      threadToast(b.conversationId).error(couldnt("merge this branch", err));
    } finally {
      setBusy(false);
    }
  };

  const discard = async (b: BranchState): Promise<void> => {
    const ok = await confirm({
      title: "Discard this branch?",
      detail: `Everything ${props.speaker} changed on it is thrown away and can't be brought back. Your own copy of the project is not touched.`,
      confirmLabel: "Discard",
      tone: "alert",
    });
    if (!ok) return;
    setBusy(true);
    try {
      await discardBranch(b.conversationId);
      toast.success("Branch discarded");
      props.onChanged();
    } catch (err) {
      threadToast(b.conversationId).error(couldnt("discard this branch", err));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div class="flex shrink-0 flex-wrap items-center gap-2 border-t border-line px-3 py-2">
      <Button
        onClick={() => void merge(props.branch)}
        disabled={busy() || !props.branch.filesChanged}
      >
        Merge
      </Button>
      <Button
        variant="danger"
        onClick={() => void discard(props.branch)}
        disabled={busy()}
      >
        Discard
      </Button>
      <Text variant="caption" tone="dim">
        Only Merge writes to your own copy of the project.
      </Text>
    </div>
  );
}
