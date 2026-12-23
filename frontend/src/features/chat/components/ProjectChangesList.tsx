import { For, Show, createMemo, createSignal, refresh } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Collapse,
  DiffView,
  Icon,
  Resource,
  Text,
  confirm,
  type TextTone,
} from "~/ui";
import { plural } from "~/lib/format";
import { couldnt } from "../couldnt";
import { putBackDetail } from "../putBack";
import {
  fetchChangeDiff,
  revertChanges,
  type ChangedFile,
  type ProjectChanges,
  type RevertReport,
} from "../data";
import { threadToast, whileShown } from "../whileShown";

/**
 * What the thread changed in the operator's own project folders, and the way to put it
 * back. Unlike a worktree's branch there is nothing to merge: these edits are already in
 * their working copy, so the decision here is whether to keep them.
 */

const STATUS: Record<ChangedFile["status"], { word: string; tone: TextTone }> =
  {
    added: { word: "ADD", tone: "nominal" },
    modified: { word: "MOD", tone: "default" },
    deleted: { word: "DEL", tone: "alert" },
  };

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

function ChangeRow(props: {
  conversationId: string;
  file: ChangedFile;
  busy: boolean;
  onRevert: () => void;
  fontStep?: number;
  softWrap?: boolean;
}): JSX.Element {
  const [open, setOpen] = createSignal(false);
  const diff = createMemo(() =>
    open() ? fetchChangeDiff(props.conversationId, props.file.id) : NOT_READ,
  );
  const status = () => STATUS[props.file.status];
  const done = () => props.file.reverted;
  return (
    <div class="border-b border-line">
      <div class="flex min-w-0 items-center gap-2 px-3 py-2">
        <button
          type="button"
          onClick={() => setOpen(!open())}
          aria-expanded={open() ? "true" : "false"}
          class="flex min-w-0 flex-1 items-baseline gap-2 text-left hover:text-bright"
        >
          <Text
            variant="meta"
            tone={done() ? "dim" : status().tone}
            class="w-10 shrink-0"
          >
            {done() ? "BACK" : status().word}
          </Text>
          <Text
            variant="body"
            tone={done() ? "dim" : "bright"}
            class="min-w-0 flex-1 truncate"
          >
            {props.file.path}
          </Text>
          <Icon
            name={open() ? "chevron-down" : "chevron-right"}
            size={12}
            class="shrink-0 text-dim"
          />
        </button>
        <Show
          when={props.file.revertible}
          fallback={
            <Text variant="meta" tone="dim" class="shrink-0">
              NO COPY
            </Text>
          }
        >
          <Show when={!done()}>
            <Button
              variant="ghost"
              disabled={props.busy}
              onClick={() => props.onRevert()}
              aria-label={`Put back ${props.file.path}`}
            >
              Put back
            </Button>
          </Show>
        </Show>
      </div>
      <Collapse open={open()}>
        <div class="border-t border-line">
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
                  <Text variant="caption" tone="dim" class="block px-3 py-2">
                    Not a text file.
                  </Text>
                }
              >
                {(patch) => (
                  <DiffView
                    diff={patch()}
                    file={props.file.path}
                    layout="hunks"
                    fontStep={props.fontStep}
                    softWrap={props.softWrap}
                    class="max-h-80"
                  />
                )}
              </Show>
            )}
          </Resource>
        </div>
      </Collapse>
    </div>
  );
}

export function ProjectChangesList(props: {
  conversationId: string;
  projects: ProjectChanges[];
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
    <div class="flex min-h-0 flex-col">
      <div class="flex shrink-0 flex-wrap items-center gap-2 px-3 py-2">
        <Text variant="caption" tone="dim" class="min-w-0 flex-1">
          Changed in your own project folders. These edits are already in your
          working copy.
        </Text>
        <Button
          variant="danger"
          disabled={busy() || pending().length === 0}
          onClick={() => void revertAll()}
        >
          Put all back
        </Button>
      </div>
      {/* Keyed by id: a re-read must not close the diffs that are open. */}
      <For each={props.projects} keyed={(project) => project.projectId}>
        {(project) => (
          <>
            <div class="flex items-baseline gap-2 border-y border-line bg-raised px-3 py-1">
              <Text variant="plate">{project().name}</Text>
              <Text variant="micro" tone="dim" class="min-w-0 truncate">
                {project().homePath}
              </Text>
            </div>
            <For each={project().files} keyed={(file) => file.id}>
              {(file) => (
                <ChangeRow
                  conversationId={props.conversationId}
                  file={file()}
                  busy={busy()}
                  onRevert={() => void revertOne(file())}
                  fontStep={props.fontStep}
                  softWrap={props.softWrap}
                />
              )}
            </For>
          </>
        )}
      </For>
    </div>
  );
}
