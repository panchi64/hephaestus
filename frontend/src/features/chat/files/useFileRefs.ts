/**
 * Binding the `@` menu to the room.
 *
 * Simpler than its `/` counterpart, because there is only one kind of row: picking a file
 * completes the token, and a message that names a picked file carries a reference to it.
 * Nothing acts.
 *
 * **Only where there is a filesystem to browse.** A thread with no project works in a
 * container with nothing in it the operator has ever seen, so `@` means nothing there and
 * the menu stays shut rather than opening empty.
 */

import { createSignal } from "solid-js";
import type {
  ComposerMenuGroup,
  ComposerMenuItem,
  ComposerTrigger,
} from "~/ui";
import { createSettled } from "~/lib/settled";
import { useProjectFiles } from "./data";

export interface ComposerFileRefs {
  groups: () => ComposerMenuGroup[];
  onQuery: (token: { trigger: ComposerTrigger; query: string } | null) => void;
  /** The path to complete the token with, or undefined when the row is no longer in the
   *  listing. Never null: that means "the row acted" to the Composer, which clears the
   *  field on it, and no file row ever acts. */
  onPick: (item: ComposerMenuItem) => string | undefined;
  /** The picked files `text` names, for the send. */
  refsIn: (text: string) => string[];
}

/** The files picked in each project, for this page's life: a refused or withdrawn message
 *  comes back as text, and sending it again has to carry the same references. */
const picked = new Map<string, Set<string>>();

export function notePicked(projectId: string, path: string): void {
  const paths = picked.get(projectId) ?? new Set<string>();
  picked.set(projectId, paths.add(path));
}

/** The text is the turn of record: a file picked and then deleted from it doesn't count. */
export const pickedIn = (projectId: string | null, text: string): string[] =>
  [...((projectId && picked.get(projectId)) || [])].filter((path) =>
    namesPath(text, path),
  );

/** Row id: the path, which is unique within a listing by construction. */
const rowId = (path: string): string => `file-${path}`;

/** The run of characters after a token that could still be part of the same path. */
const PATH_RUN = /^[^\s"'`,;:)\]}>]*/;

/** `text` names `@path` as a whole token rather than as the head of a longer one.
 *
 *  A plain `includes` is not this rule: `@src/a.ts` is a substring of `@src/a.tsx`, so a
 *  reference the operator has typed *past* would ride the send naming a file the message
 *  does not. The backend applies the same rule when carrying references through an edit
 *  (`routes/chat._names_path`), and the two have to agree — they are the same question
 *  asked at two moments.
 *
 *  **A trailing dot is punctuation, not an extension.** "please read @src/a.ts." is an
 *  ordinary sentence and the commonest way a path is written in one, so a rule that only
 *  asked "is the next character path-shaped" would drop the reference on a full stop while
 *  correctly dropping it on `.bak`. The two are told apart by what comes *after* the dots:
 *  nothing more of the path means the sentence ended. */
export function namesPath(text: string, path: string): boolean {
  const token = `@${path}`;
  for (
    let start = text.indexOf(token);
    start !== -1;
    start = text.indexOf(token, start + 1)
  ) {
    const run = PATH_RUN.exec(text.slice(start + token.length))![0];
    if (run === "" || /^\.+$/.test(run)) return true;
  }
  return false;
}

/** The path behind a picked row, or undefined when the listing no longer holds it — a
 *  refetch between the menu drawing and the click. */
export function pickedPath(
  entries: readonly { path: string }[],
  itemId: string,
): string | undefined {
  return entries.find((file) => rowId(file.path) === itemId)?.path;
}

export function createComposerFileRefs(
  projectId: () => string | null,
  conversationId: () => string | null,
): ComposerFileRefs {
  const [query, setQuery] = createSignal<string | null>(null);
  const files = createSettled(
    useProjectFiles(projectId, conversationId, query),
  ).value;

  const groups = (): ComposerMenuGroup[] => {
    // `files` never waits: the menu opens on a keystroke and must not hold the room
    // behind it, so it stays shut until the first rows arrive.
    const listing = files();
    if (query() === null || !listing || listing.entries.length === 0) return [];
    return [
      {
        id: "files",
        // The label says which tree answered, because the two genuinely differ: a
        // worktree is cut from the project's base ref, so the operator's uncommitted
        // work is in one and not the other.
        label: listing.root === "worktree" ? "Files in this branch" : "Files",
        items: listing.entries.map((file): ComposerMenuItem => ({
          id: rowId(file.path),
          label: file.name,
          // The path under the name, not instead of it: the operator is looking for a
          // file and then checking which one, in that order.
          detail: file.path,
        })),
      },
    ];
  };

  return {
    groups,
    onQuery: (token) => {
      // `/` is the command menu's trigger, not this one's. Reporting null rather than
      // ignoring keeps one menu open at a time.
      setQuery(token?.trigger === "@" ? token.query : null);
    },
    onPick: (item) => {
      const path = pickedPath(files()?.entries ?? [], item.id);
      const project = projectId();
      if (path && project) notePicked(project, path);
      return path;
    },
    refsIn: (text) => pickedIn(projectId(), text),
  };
}
