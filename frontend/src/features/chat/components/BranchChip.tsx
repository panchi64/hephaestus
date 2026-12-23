import { Show } from "solid-js";
import type { JSX } from "@solidjs/web";
import { Button, StatusFlag } from "~/ui";
import type { BranchState } from "../data";

/**
 * What a worktree thread has changed, as a diffstat that opens the Changes surface beside the
 * thread. A thread with no worktree renders nothing: its branch read answers 404.
 *
 * `behind`, how far the base has moved since, is the one figure in an accent, as it decides
 * whether a merge lands cleanly. The backend sends 0 both for level and for "could not tell".
 */
export function BranchChip(props: {
  branch: () => BranchState | null | undefined;
  onOpen: () => void;
}): JSX.Element {
  return (
    <Show when={props.branch()}>
      {(b) => (
        /* Sized to the chat header's other actions rather than to a toolbar chip —
           it is a control in that row, and a shorter one beside them reads as a
           different kind of thing. */
        <Button
          variant="ghost"
          leading="branch"
          onClick={props.onOpen}
          // Spelled out rather than left to the glyphs: the visible readout is mono
          // shorthand, and a screen reader hitting "+12 −3 · 4 BEHIND" reads arithmetic.
          aria-label={
            `Review this thread's changes: ${b().filesChanged} file` +
            `${b().filesChanged === 1 ? "" : "s"} changed` +
            (b().behind > 0
              ? `, ${b().behind} commit${b().behind === 1 ? "" : "s"} behind ${b().baseRef}`
              : "")
          }
        >
          {b().branch} · {b().filesChanged} FILE
          {b().filesChanged === 1 ? "" : "S"} +{b().insertions} −{b().deletions}
          {/* Inside the button, after the diffstat, because it qualifies the diffstat:
              "this is what changed, and this is how much has changed under it". A
              separate control beside it would be a second thing to press for one fact.
              `aria-hidden` on the flag's own text — the button's label above already
              says it in words, and the flag would otherwise repeat it as shorthand. */}
          <Show when={b().behind > 0}>
            <span aria-hidden="true" class="contents">
              <StatusFlag status="warn" dot class="ml-1">
                {`${b().behind} BEHIND`}
              </StatusFlag>
            </span>
          </Show>
        </Button>
      )}
    </Show>
  );
}
