import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { plural } from "~/lib/format";
import { Button, DiffBar, diffBarLabel, StatusFlag } from "~/ui";
import type { BranchState } from "../data";

/** The figures the chip draws, in words: its name for a screen reader. */
function spoken(b: BranchState): string {
  const parts = [`${plural(b.filesChanged, "file")} changed`];
  if (b.insertions + b.deletions > 0)
    parts.push(diffBarLabel(b.insertions, b.deletions));
  if (b.behind > 0)
    parts.push(`${plural(b.behind, "commit")} behind ${b.baseRef}`);
  return `Review this thread's changes: ${parts.join(", ")}`;
}

/**
 * A worktree thread's branch and how much it has changed, which opens the Changes surface
 * beside the thread. A thread with no worktree renders nothing: its branch read answers 404.
 *
 * `behind`, how far the base has moved since, is flagged, as it decides whether a merge lands
 * cleanly. The backend sends 0 both for level and for "could not tell".
 */
export function BranchChip(props: {
  branch: () => BranchState | null | undefined;
  onOpen: () => void;
}): JSX.Element {
  return (
    <Show when={props.branch()}>
      {(b) => (
        <Button
          variant="ghost"
          leading="branch"
          onClick={props.onOpen}
          aria-label={spoken(b())}
        >
          {b().branch}
          <DiffBar added={b().insertions} removed={b().deletions} />
          <Show when={b().behind > 0}>
            <StatusFlag status="warn" class="ml-1">
              {`${b().behind} behind`}
            </StatusFlag>
          </Show>
        </Button>
      )}
    </Show>
  );
}
