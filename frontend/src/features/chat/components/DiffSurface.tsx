import { For, Show, createMemo, createSignal } from "solid-js";
import type { JSX } from "@solidjs/web";
import {
  Button,
  Collapse,
  DiffView,
  EmptyState,
  Icon,
  Segmented,
  Text,
  confirm,
  toast,
  type TextTone,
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
import { PaneToolbar } from "./PaneFrame";

/**
 * A worktree thread's changes, merged or discarded here.
 * Merge is the only action that writes the operator's checkout, so no agent tool can call it.
 * File order, category and risk come from the backend verbatim: never sort or re-band.
 */

// The maps fall back to the raw slug: a value the backend adds later must not render blank.
const RISK_BAND: Record<string, { label: string; tone: TextTone }> = {
  high: { label: "High risk", tone: "alert" },
  elevated: { label: "Elevated risk", tone: "warn" },
  normal: { label: "The rest", tone: "dim" },
};

/** The status is spelled out; colour only reinforces it (design §12). */
const STATUS_WORD: Record<string, { word: string; tone: TextTone }> = {
  added: { word: "ADD", tone: "nominal" },
  modified: { word: "MOD", tone: "default" },
  deleted: { word: "DEL", tone: "alert" },
  renamed: { word: "REN", tone: "info" },
  copied: { word: "CPY", tone: "info" },
  "type-changed": { word: "TYPE", tone: "warn" },
  unmerged: { word: "CONF", tone: "warn" },
};

function statusOf(status: string): { word: string; tone: TextTone } {
  return (
    STATUS_WORD[status] ?? {
      word: status.toUpperCase().slice(0, 6),
      tone: "dim",
    }
  );
}

function bandOf(risk: string): { label: string; tone: TextTone } {
  return RISK_BAND[risk] ?? { label: `${risk} risk`, tone: "dim" };
}

function FileRow(props: {
  file: FileChange;
  patch: string;
  /** Held by the list by path: a refetch rebuilds every row. */
  open: boolean;
  onToggle: () => void;
  fontStep?: number;
  softWrap?: boolean;
}): JSX.Element {
  const open = (): boolean => props.open;
  const status = createMemo(() => statusOf(props.file.status));
  const deleted = () => props.file.status === "deleted";

  return (
    <div class="border-b border-line">
      <button
        type="button"
        onClick={() => props.onToggle()}
        aria-expanded={open() ? "true" : "false"}
        class="flex w-full min-w-0 flex-col gap-1 px-3 py-2 text-left hover:bg-raised"
      >
        <div class="flex min-w-0 items-baseline gap-2">
          <Text
            variant="meta"
            tone={status().tone}
            class="w-10 shrink-0 tabular-nums"
          >
            {status().word}
          </Text>
          <Text
            variant="body"
            tone={deleted() ? "dim" : "bright"}
            class={
              deleted()
                ? "min-w-0 flex-1 truncate line-through"
                : "min-w-0 flex-1 truncate"
            }
          >
            {props.file.path}
          </Text>
          <Show
            when={!props.file.binary}
            fallback={
              <Text variant="meta" tone="dim" class="shrink-0">
                BINARY
              </Text>
            }
          >
            <Text variant="code" class="shrink-0 tabular-nums">
              <Text variant="code" tone="nominal">
                +{props.file.insertions}
              </Text>{" "}
              <Text variant="code" tone="alert">
                −{props.file.deletions}
              </Text>
            </Text>
          </Show>
          <Icon
            name={open() ? "chevron-down" : "chevron-right"}
            size={12}
            class="shrink-0 text-dim"
          />
        </div>

        <Show when={props.file.oldPath}>
          {(from) => (
            <Text
              variant="micro"
              tone="dim"
              class="min-w-0 truncate pl-6 @md:pl-12"
            >
              was {from()}
            </Text>
          )}
        </Show>

        <div class="flex min-w-0 flex-wrap items-baseline gap-x-2 pl-6 @md:pl-12">
          <Text variant="plate" tone="dim" class="shrink-0">
            {props.file.category}
          </Text>
          <Text
            variant="caption"
            tone={deleted() ? "alert" : "dim"}
            class="min-w-0 flex-1"
          >
            {props.file.reason}
          </Text>
        </div>
      </button>

      <Collapse open={open()}>
        {/* Capped so a long diff can't swallow the list; PATCH shows it all. */}
        <div class="border-t border-line">
          <DiffView
            diff={props.patch}
            file={props.file.path}
            layout="hunks"
            fontStep={props.fontStep}
            softWrap={props.softWrap}
            class="max-h-80"
          />
        </div>
      </Collapse>
    </div>
  );
}

/** Rows in arrival order, with a heading wherever the risk changes. */
export function FileList(props: {
  files: FileChange[];
  patch: string;
  fontStep?: number;
  softWrap?: boolean;
}): JSX.Element {
  const banded = createMemo(() => {
    const runs = new Map<string, number>();
    for (const f of props.files) runs.set(f.risk, (runs.get(f.risk) ?? 0) + 1);
    return props.files.map((file, i) => ({
      file,
      opens: i === 0 || props.files[i - 1].risk !== file.risk,
      count: runs.get(file.risk) ?? 0,
    }));
  });

  const [open, setOpen] = createSignal<ReadonlySet<string>>(new Set());
  const toggle = (path: string): void => {
    setOpen((prev) => {
      const next = new Set(prev);
      if (!next.delete(path)) next.add(path);
      return next;
    });
  };

  return (
    <div class="h-full overflow-auto scrollbar-thin">
      <For each={banded()}>
        {(row) => (
          <>
            <Show when={row.opens}>
              {/* `z-30` keeps an expanded diff's sticky bands from painting over this. */}
              <div class="sticky top-0 z-30 flex items-baseline gap-2 border-y border-line bg-raised px-3 py-1">
                <Text variant="plate" tone={bandOf(row.file.risk).tone}>
                  {bandOf(row.file.risk).label}
                </Text>
                <Text variant="micro" tone="dim" class="ml-auto tabular-nums">
                  {row.count}
                </Text>
              </div>
            </Show>
            <FileRow
              file={row.file}
              patch={props.patch}
              open={open().has(row.file.path)}
              onToggle={() => toggle(row.file.path)}
              fontStep={props.fontStep}
              softWrap={props.softWrap}
            />
          </>
        )}
      </For>
    </div>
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
      <ul class="max-h-64 divide-y divide-line overflow-y-auto border border-line">
        <For each={props.files}>
          {(file) => (
            <li class="flex items-baseline gap-2 px-2 py-1">
              <Text
                variant="code"
                tone="bright"
                class="min-w-0 flex-1 truncate"
                title={file.path}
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

export function DiffSurface(props: {
  branch: () => BranchState | null | undefined;
  onChanged: () => void;
  speaker: string;
  fontStep?: number;
  softWrap?: boolean;
}): JSX.Element {
  const [busy, setBusy] = createSignal(false);
  const [tab, setTab] = createSignal<"files" | "patch">("files");

  const stat = (b: BranchState): string => `+${b.insertions} −${b.deletions}`;

  /** `files` is absent from older backends. */
  const files = (b: BranchState): FileChange[] => b.files ?? [];

  const merge = async (b: BranchState): Promise<void> => {
    const ok = await confirm({
      title: `Merge ${plural(b.filesChanged, "file")} into ${b.baseRef}?`,
      detail:
        "This writes to your own copy of the project. The files below are overwritten with this branch's changes. If one conflicts with a change of yours, nothing is merged.",
      confirmLabel: "Merge",
      during: whileShown(b.conversationId),
      content: () => <MergedFiles files={files(b)} />,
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
    <Show
      when={props.branch()}
      fallback={
        <EmptyState
          icon="branch"
          message="No branch"
          hint="Only a worktree thread works on a branch of its own."
        />
      }
    >
      {(b) => (
        <div class="flex h-full min-h-0 flex-col">
          <div class="flex shrink-0 flex-wrap items-center gap-x-3 gap-y-1 px-3 py-2">
            <Text variant="micro" tone="dim" class="min-w-0 truncate">
              {b().filesChanged} file{b().filesChanged === 1 ? "" : "s"} against{" "}
              {b().baseRef} · {stat(b())}
            </Text>

            <Show when={b().ahead}>
              {(ahead) => (
                <Text variant="micro" tone="dim" class="shrink-0">
                  {ahead()} COMMIT{ahead() === 1 ? "" : "S"}
                </Text>
              )}
            </Show>

            <Show when={b().behind}>
              {(behind) => (
                <Text variant="micro" tone="warn" class="shrink-0">
                  {behind()} behind {b().baseRef}
                </Text>
              )}
            </Show>
            <Show when={b().lastCommitAt}>
              {(at) => (
                <Text variant="micro" tone="dim" class="shrink-0">
                  Last commit {relativeTime(at())}
                </Text>
              )}
            </Show>
          </div>

          <Show when={files(b()).length}>
            <PaneToolbar>
              <Segmented
                aria-label="What to read"
                fill={false}
                value={tab()}
                onChange={setTab}
                options={[
                  {
                    value: "files",
                    label: "Files",
                    description: "Every changed file, ranked by risk.",
                  },
                  {
                    value: "patch",
                    label: "Patch",
                    description: "The whole diff, end to end.",
                  },
                ]}
              />
            </PaneToolbar>
          </Show>

          <div class="min-h-0 flex-1">
            <Show
              when={b().patch || files(b()).length}
              fallback={
                <EmptyState
                  icon="branch"
                  message="Nothing changed yet"
                  hint={`${props.speaker} has not written anything on this branch.`}
                />
              }
            >
              <Show
                when={files(b()).length && tab() === "files"}
                fallback={
                  <DiffView
                    diff={b().patch}
                    fontStep={props.fontStep}
                    softWrap={props.softWrap}
                    class="h-full"
                  />
                }
              >
                <FileList
                  files={files(b())}
                  patch={b().patch}
                  fontStep={props.fontStep}
                  softWrap={props.softWrap}
                />
              </Show>
            </Show>
          </div>

          <div class="flex shrink-0 flex-wrap items-center gap-2 px-3 py-2">
            <Button
              onClick={() => void merge(b())}
              disabled={busy() || !b().filesChanged}
            >
              Merge
            </Button>
            <Button
              variant="danger"
              onClick={() => void discard(b())}
              disabled={busy()}
            >
              Discard
            </Button>
            <Text variant="caption" tone="dim">
              Only Merge writes to your own copy of the project.
            </Text>
          </div>
        </div>
      )}
    </Show>
  );
}
