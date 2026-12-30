import type { PutBackResult, TurnChanges, TurnFile } from "./data/putBack";
import type { RewindRow } from "./rewindRestore";

/** A turn's changes as the confirmation lists them: what putting back does to each file. */
export function putBackRows(changes: TurnChanges): RewindRow[] {
  return changes.projects.flatMap((project) =>
    project.files.map((file): RewindRow => ({
      key: `${project.projectId}:${file.path}`,
      path: file.path,
      projectId: project.projectId,
      mark: {
        label: file.status === "added" ? "Delete" : "Restore",
        tone: "dim",
      },
    })),
  );
}

/** What putting a turn back leaves as it is. */
export function putBackNote(changes: TurnChanges): string {
  const kept =
    "A file changed again since this turn is left as it is. Files over 4 MiB and regenerable folders such as node_modules are not kept.";
  if (changes.notCovered.length === 0) return kept;
  return `${kept} Changes in ${changes.notCovered.join(", ")} can't be put back.`;
}

/** Said in place of the confirmation when there is nothing to put back. */
export function nothingToPutBack(changes: TurnChanges): string {
  return changes.notCovered.length === 0
    ? "This turn changed no files in your projects."
    : `This turn changed no files that can be put back. Changes in ${changes.notCovered.join(", ")} aren't kept.`;
}

/** What putting one file back does to it, for the confirmation. */
export function putBackDetail(status: TurnFile["status"]): string {
  const effect = {
    added: "This thread created it, so putting it back deletes it.",
    modified:
      "What it holds now is overwritten with how it was before this thread changed it.",
    deleted: "This thread deleted it, so putting it back creates it again.",
  }[status];
  return `${effect} If it changed again since, it is left as it is.`;
}

export function putBackSummary(result: PutBackResult): string {
  const put = `Put back ${result.reverted} file${result.reverted === 1 ? "" : "s"}.`;
  const kept = result.skipped.length;
  if (kept === 0) return put;
  return `${put} Left ${kept} that changed since: ${result.skipped
    .map((s) => s.path)
    .join(", ")}.`;
}
