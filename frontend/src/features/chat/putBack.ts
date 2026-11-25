import type { PutBackResult, TurnChanges } from "./data/putBack";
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

export function putBackSummary(result: PutBackResult): string {
  const put = `Put back ${result.reverted} file${result.reverted === 1 ? "" : "s"}.`;
  const kept = result.skipped.length;
  if (kept === 0) return put;
  return `${put} Left ${kept} that changed since: ${result.skipped
    .map((s) => s.path)
    .join(", ")}.`;
}
