import { For, Show, createMemo, createSignal, refresh } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, DiffView, Resource, Text, confirm } from "~/ui";
import { plural } from "~/lib/format";
import { couldnt } from "../couldnt";
import { changeWord, emptyDiffNote } from "../fileChanges";
import { putBackDetail } from "../putBack";
import {
  fetchChangeDiff,
  revertChanges,
  type ChangedFile,
  type ProjectChanges,
  type RevertReport,
} from "../data";
import { threadToast, whileShown } from "../whileShown";
import { ChangeFileRow, type OpenFiles } from "./ChangeFileRow";
import { ChangesSection } from "./ChangesSection";
import { FolderLabel } from "./surfaceChrome";

const NOT_READ = { path: "", patch: null };

function toastReport(thread: string, report: RevertReport): void {
  const say = threadToast(thread);
  const back = report.reverted.length;
  if (back) say.success(`Put back ${plural(back, "file")}`);
  for (const skipped of report.skipped) {
    // The backend's reason, verbatim: it names why this one file was left alone.
    say.error(`${skipped.path} was left as it is: ${skipped.reason}.`);
  }
}

function ProjectFile(props: {
  conversationId: string;
  file: ChangedFile;
  busy: boolean;
  open: boolean;
  onToggle: () => void;
  onRevert: () => void;
  fontStep?: number;
  softWrap?: boolean;
}): JSX.Element {
  const diff = createMemo(() =>
    props.open
      ? fetchChangeDiff(props.conversationId, props.file.id)
      : NOT_READ,
  );
  return (
    <ChangeFileRow
      path={props.file.path}
      status={
        props.file.reverted
          ? { word: "Put back", tone: "dim" }
          : changeWord(props.file.status)
      }
      past={props.file.reverted}
      gone={props.file.status === "deleted" && !props.file.reverted}
      detail={
        props.file.revertible ? undefined : (
          <Text variant="caption" tone="dim">
            Can't put back: it was too large to keep a copy
          </Text>
        )
      }
      aside={
        props.file.revertible && !props.file.reverted ? (
          <Button
            variant="ghost"
            size="sm"
            disabled={props.busy}
            onClick={() => props.onRevert()}
            aria-label={`Put back ${props.file.path}`}
          >
            Put back
          </Button>
        ) : undefined
      }
      open={props.open}
      onToggle={props.onToggle}
    >
      <Resource
        data={diff}
        loadingLabel="Reading…"
        errorMessage="Couldn't read this change"
        onRetry={() => void refresh(diff)}
      >
        {(read) => (
          <Show
            when={read().patch}
            fallback={
              <Text as="p" variant="caption" tone="dim" class="px-3 py-2">
                {read().patch === ""
                  ? emptyDiffNote(props.file)
                  : "Not a text file, so there is nothing to compare."}
              </Text>
            }
          >
            {(patch) => (
              <DiffView
                flow
                diff={patch()}
                file={props.file.path}
                fontStep={props.fontStep}
                softWrap={props.softWrap}
              />
            )}
          </Show>
        )}
      </Resource>
    </ChangeFileRow>
  );
}

/** What the thread changed in the operator's own folders. Unlike a branch, there is nothing
 *  to merge: each edit is already in their copy, to be kept or put back. */
export function ProjectChangesList(props: {
  conversationId: string;
  projects: ProjectChanges[];
  /** Keyed by the change's id. */
  open: OpenFiles;
  onChanged: () => void;
  fontStep?: number;
  softWrap?: boolean;
}): JSX.Element {
  const [busy, setBusy] = createSignal(false);
  const pending = () =>
    props.projects.flatMap((p) =>
      p.files.filter((f) => !f.reverted && f.revertible),
    );

  const revert = async (thread: string, ids?: string[]): Promise<void> => {
    setBusy(true);
    try {
      toastReport(thread, await revertChanges(thread, ids));
      props.onChanged();
    } catch (err) {
      threadToast(thread).error(
        couldnt(
          ids?.length === 1 ? "put the file back" : "put the files back",
          err,
        ),
      );
    } finally {
      setBusy(false);
    }
  };

  // Both read the thread before they ask: the page can move to another behind the question.
  const revertOne = async (file: ChangedFile): Promise<void> => {
    const thread = props.conversationId;
    const ok = await confirm({
      title: `Put back ${file.path}?`,
      during: whileShown(thread),
      detail: putBackDetail(file.status),
      confirmLabel: "Put back",
      tone: "alert",
    });
    if (ok) await revert(thread, [file.id]);
  };

  const revertAll = async (): Promise<void> => {
    const thread = props.conversationId;
    const ok = await confirm({
      title: `Put back ${plural(pending().length, "file")}?`,
      detail:
        "Each file this thread changed in your projects is overwritten with how it was before, and files it created are deleted. A file changed again since is left as it is.",
      confirmLabel: "Put all back",
      tone: "alert",
    });
    if (ok) await revert(thread);
  };

  return (
    <ChangesSection
      title="In your folders"
      summary={
        <Text variant="caption" tone="dim">
          These edits are already in your working copy.
        </Text>
      }
      action={
        <Button
          variant="danger"
          size="sm"
          disabled={busy() || pending().length === 0}
          onClick={() => void revertAll()}
        >
          Put all back
        </Button>
      }
    >
      {/* Keyed by id: a re-read must not close the diffs that are open. */}
      <For each={props.projects} keyed={(project) => project.projectId}>
        {(project) => (
          <div>
            <div class="flex items-baseline gap-2 border-b border-line px-3 pt-3 pb-1">
              <Text as="h4" variant="plate" tone="dim" class="shrink-0">
                {project().name}
              </Text>
              <FolderLabel path={project().homePath} />
            </div>
            <For each={project().files} keyed={(file) => file.id}>
              {(file) => (
                <ProjectFile
                  conversationId={props.conversationId}
                  file={file()}
                  busy={busy()}
                  open={props.open.has(file().id)}
                  onToggle={() => props.open.toggle(file().id)}
                  onRevert={() => void revertOne(file())}
                  fontStep={props.fontStep}
                  softWrap={props.softWrap}
                />
              )}
            </For>
          </div>
        )}
      </For>
    </ChangesSection>
  );
}
