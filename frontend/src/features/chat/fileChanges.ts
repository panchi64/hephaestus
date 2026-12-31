/** How a changed file reads in the Changes list. */

import type { TextTone } from "~/ui";
import type { ChangedFile, FileChange } from "./data";

export interface ChangeWord {
  word: string;
  tone: TextTone;
}

export const MODIFIED: ChangeWord = { word: "Modified", tone: "dim" };

const WORDS: Record<string, ChangeWord> = {
  added: { word: "Added", tone: "nominal" },
  modified: MODIFIED,
  deleted: { word: "Deleted", tone: "alert" },
  renamed: { word: "Renamed", tone: "info" },
  copied: { word: "Copied", tone: "info" },
  "type-changed": { word: "Type changed", tone: "warn" },
  unmerged: { word: "Conflict", tone: "warn" },
};

/** A status the backend adds later reads as its own name. */
export function changeWord(status: string): ChangeWord {
  const words = status.replaceAll(/[-_]/g, " ");
  return (
    WORDS[status] ?? {
      word: words.charAt(0).toUpperCase() + words.slice(1),
      tone: "dim",
    }
  );
}

/** Past this many changed lines a diff opens only when its own row is clicked. */
const LARGE = 400;
/** Files written by a tool, whose diffs nobody reads line by line. */
const GENERATED =
  /(^|\/)([^/]*\.lock|bun\.lockb|package-lock\.json|pnpm-lock\.yaml|go\.sum|[^/]*\.min\.(js|css|mjs)|[^/]*\.map)$/;

export const isGenerated = (path: string): boolean => GENERATED.test(path);

export const isLargeDiff = (
  file: Pick<FileChange, "path" | "insertions" | "deletions" | "binary">,
): boolean =>
  !file.binary &&
  (file.insertions + file.deletions > LARGE || isGenerated(file.path));

/** Why a changed file's diff is empty. The backend gives the same empty diff for two equal
 *  texts and for two it doesn't have. */
export function emptyDiffNote(
  file: Pick<ChangedFile, "status" | "reverted" | "revertible">,
): string {
  if (!file.revertible)
    return "No copy was kept, so there is nothing to compare.";
  if (file.reverted || file.status === "modified")
    return "The file is as it was before this thread changed it.";
  return "There is no text in this file to compare.";
}

export interface RiskGroup {
  risk: string;
  files: FileChange[];
}

/** Runs of files of one risk, in the backend's order, which is its verdict. */
export function riskGroups(files: readonly FileChange[]): RiskGroup[] {
  const groups: RiskGroup[] = [];
  for (const file of files) {
    const last = groups.at(-1);
    if (last?.risk === file.risk) last.files.push(file);
    else groups.push({ risk: file.risk, files: [file] });
  }
  return groups;
}
