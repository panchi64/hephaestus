import { createMemo, For, Show, type Accessor } from "solid-js";
import type { JSX } from "@solidjs/web";
import { ListRow, Resource as ResourceView, Text, cx } from "~/ui";
import type { FileChange } from "../data";
import type { WorktreeListing } from "../data/worktreeFiles";
import { groupByDirectory, type FileTreeRow } from "./fileTreeRows";
import { FolderLabel, PathLabel, SurfaceBody } from "./surfaceChrome";

/** The letter a changed row shows, and the word it stands for. */
const MARKS: Record<FileChange["status"], [string, string]> = {
  added: ["A", "Added"],
  modified: ["M", "Modified"],
  deleted: ["D", "Deleted"],
  renamed: ["R", "Renamed"],
  copied: ["C", "Copied"],
  "type-changed": ["T", "Type changed"],
  unmerged: ["U", "Conflict"],
};

/** Monochrome: red and green stay with the diff. */
function mark(change: FileChange): JSX.Element {
  // A status the backend adds later still marks its file.
  const [letter, word] = MARKS[change.status] ?? ["·", "Changed"];
  return (
    <Text variant="micro" tone="bright" title={word}>
      <span aria-hidden="true">{letter}</span>
      <span class="sr-only">{word}</span>
    </Text>
  );
}

/** The thread's worktree as it stands, its changed files marked. When `root` is `"project"`
 *  the listing is the operator's own checkout, so the thread's changes are not laid over it. */
export function WorktreeFileTree(props: {
  listing: Accessor<WorktreeListing>;
  onRetry?: () => void;
  selectedPath: string | null;
  onSelectPath: (path: string) => void;
  /** The thread's changed files, keyed by path; empty when there is no branch. */
  changes: Map<string, FileChange>;
  /** Hide everything the thread did not touch. */
  editedOnly?: boolean;
  /** Lay out as a fixed side column with a rule, rather than filling. */
  inline?: boolean;
}): JSX.Element {
  const present = createMemo(() => new Set(props.listing().paths));

  // Paths the diff names but the listing lacks, such as deletions, which must still show.
  const missing = createMemo(() =>
    props.listing().root === "worktree"
      ? [...props.changes.keys()].filter((p) => !present().has(p))
      : [],
  );

  const rows = createMemo((): FileTreeRow[] => {
    const paths = props.listing().paths;
    const shown = props.editedOnly
      ? paths.filter((p) => props.changes.has(p))
      : paths;
    return groupByDirectory(shown);
  });

  const fileRow = (
    path: string,
    label: string | JSX.Element,
    nested = false,
  ) => {
    const change = props.changes.get(path);
    return (
      <ListRow
        label={label}
        leading="file"
        selected={props.selectedPath === path}
        onClick={() => props.onSelectPath(path)}
        class={nested ? "pl-6" : undefined}
        right={change ? mark(change) : undefined}
      />
    );
  };

  return (
    <div
      class={cx(
        "flex min-h-0 min-w-0 flex-col",
        props.inline
          ? "w-56 shrink-0 border-r border-line @4xl:w-72"
          : "h-full flex-1",
      )}
    >
      <SurfaceBody flush>
        <div>
          <ResourceView
            data={props.listing}
            onRetry={props.onRetry}
            loadingLabel="Reading the project's files"
            errorMessage="Couldn't read the project's files"
            isEmpty={() => rows().length === 0}
            emptyMessage={
              props.editedOnly ? "No files changed" : "No files in this project"
            }
          >
            {(listing) => (
              <>
                <Show when={listing().root === "project"}>
                  <div class="px-3 pb-2">
                    <Text variant="caption" tone="dim">
                      Showing your own copy of the project. This thread has no
                      worktree yet.
                    </Text>
                  </div>
                </Show>
                <For each={rows()}>
                  {(row) =>
                    row.kind === "dir" ? (
                      <div class="px-3 pt-3 pb-1">
                        <FolderLabel path={row.name} />
                      </div>
                    ) : (
                      fileRow(row.path, row.label, row.depth > 0)
                    )
                  }
                </For>
                <Show when={missing().length > 0}>
                  <div class="px-3 pt-3 pb-1">
                    <Text variant="caption" tone="dim">
                      Changed, not in the tree
                    </Text>
                  </div>
                  <For each={missing()}>
                    {(path) =>
                      fileRow(path, <PathLabel path={path} tone="default" />)
                    }
                  </For>
                </Show>
                <Show when={listing().truncated}>
                  <div class="px-3 py-2">
                    <Text variant="caption" tone="dim">
                      The project has more files than this list shows.
                    </Text>
                  </div>
                </Show>
              </>
            )}
          </ResourceView>
        </div>
      </SurfaceBody>
    </div>
  );
}
