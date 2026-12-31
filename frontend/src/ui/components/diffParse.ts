/** Unified-diff text, git's or difflib's, as files, hunks and numbered lines. */

export interface DiffLine {
  /** `note` belongs to neither side, such as "No newline at end of file". */
  kind: "context" | "add" | "del" | "note";
  /** The line without its marker. */
  text: string;
  oldNo?: number;
  newNo?: number;
}

export interface DiffHunk {
  key: string;
  /** What git put after the range, usually the enclosing function; "" for none. */
  heading: string;
  /** The first and last line it covers, on the new side, or the old where nothing is left. */
  from: number;
  to: number;
  adds: number;
  dels: number;
  lines: DiffLine[];
}

export interface DiffFile {
  key: string;
  /** "" on the side where the file does not exist. */
  path: string;
  oldPath: string;
  hunks: DiffHunk[];
  /** What happened to a file with no text to compare, in a sentence. */
  notes: string[];
}

const HUNK = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@ ?(.*)$/;

const ESCAPES: Record<string, number> = {
  a: 7,
  b: 8,
  t: 9,
  n: 10,
  v: 11,
  f: 12,
  r: 13,
  '"': 34,
  "\\": 92,
};

/** A path as git writes it: quoted, with its bytes escaped in octal, when it isn't plain. */
function unquote(path: string): string {
  if (!path.startsWith('"') || !path.endsWith('"') || path.length < 2)
    return path;
  const bytes: number[] = [];
  const encoder = new TextEncoder();
  for (const [part, octal, letter] of path
    .slice(1, -1)
    .matchAll(/\\([0-7]{3})|\\(.)|[^\\]+/gs))
    if (octal) bytes.push(Number.parseInt(octal, 8));
    else if (letter) bytes.push(ESCAPES[letter] ?? letter.charCodeAt(0));
    else bytes.push(...encoder.encode(part));
  return new TextDecoder().decode(new Uint8Array(bytes));
}

/** The path on a `---` or `+++` line, without git's `a/` or `b/`; "" for no file. */
function sidePath(raw: string): string {
  const path = unquote(raw.replace(/\t.*$/, ""));
  return path === "/dev/null" ? "" : path.replace(/^[ab]\//, "");
}

/** The two paths of a `diff --git` line. Unquoted, a space can't be told from the gap
 *  between them, so equal halves are tried first: only a rename's differ, and a rename
 *  names both again on lines of its own. */
function headerPaths(rest: string): [string, string] | null {
  const quoted = /^("(?:[^"\\]|\\.)*"|\S+) ("(?:[^"\\]|\\.)*"|\S+)$/.exec(rest);
  if (quoted) return [sidePath(quoted[1]), sidePath(quoted[2])];
  const half = (rest.length - 1) / 2;
  const [a, b] = [rest.slice(0, half), rest.slice(half + 1)];
  if (rest[half] === " " && a.slice(2) === b.slice(2))
    return [sidePath(a), sidePath(b)];
  const cut = rest.lastIndexOf(" b/");
  return cut < 0
    ? null
    : [sidePath(rest.slice(0, cut)), sidePath(rest.slice(cut + 1))];
}

/** A line that comments on the diff, without its backslash. */
const noteText = (raw: string): string => raw.replace(/^\\ ?/, "");

/** What git says about a file between its header and its first hunk. */
interface Preamble {
  added: boolean;
  deleted: boolean;
  binary: boolean;
  renamed: boolean;
  copied: boolean;
  modes: { old?: string; new?: string };
  other: string[];
}

function notesOf(told: Preamble, hunks: DiffHunk[]): string[] {
  const notes = [...told.other];
  const { old, new: now } = told.modes;
  if (old && now && old !== now)
    notes.push(
      now.endsWith("755")
        ? "Can now be run as a program."
        : old.endsWith("755")
          ? "Can no longer be run as a program."
          : `Its file mode changed from ${old} to ${now}.`,
    );
  if (told.binary)
    notes.push("Not a text file, so there is nothing to compare.");
  else if (hunks.length === 0) {
    if (told.renamed) notes.push("Renamed, with nothing else changed.");
    else if (told.copied) notes.push("Copied, with nothing else changed.");
    else if (told.added) notes.push("An empty file.");
    else if (told.deleted) notes.push("The file was empty.");
  }
  return notes;
}

/** Every file in `diff`, in order. A hunk ends when its own counts say so, so a removed line
 *  that begins with `--` stays a line. */
export function parseDiff(diff: string): DiffFile[] {
  const files: DiffFile[] = [];
  const told = new Map<DiffFile, Preamble>();
  let file: DiffFile | undefined;
  let hunk: DiffHunk | undefined;
  let oldNo = 0;
  let newNo = 0;
  let oldLeft = 0;
  let newLeft = 0;

  const open = (): DiffFile => {
    const next: DiffFile = {
      key: `f${files.length}`,
      path: "",
      oldPath: "",
      hunks: [],
      notes: [],
    };
    files.push(next);
    told.set(next, {
      added: false,
      deleted: false,
      binary: false,
      renamed: false,
      copied: false,
      modes: {},
      other: [],
    });
    hunk = undefined;
    return next;
  };

  for (const raw of diff.replace(/\n$/, "").split("\n")) {
    const range = HUNK.exec(raw);
    // No line of a hunk can begin with `@@`, so one there means its counts were wrong.
    const inside = hunk !== undefined && !range && (oldLeft > 0 || newLeft > 0);

    if (raw.startsWith("diff --git ")) {
      file = open();
      const named = headerPaths(raw.slice("diff --git ".length));
      if (named) [file.oldPath, file.path] = named;
      continue;
    }
    if (hunk && raw.startsWith("\\")) {
      hunk.lines.push({ kind: "note", text: noteText(raw) });
      continue;
    }
    if (hunk && inside) {
      const text = raw.slice(1);
      if (raw.startsWith("+")) {
        hunk.lines.push({ kind: "add", text, newNo: newNo++ });
        hunk.adds++;
        newLeft--;
      } else if (raw.startsWith("-")) {
        hunk.lines.push({ kind: "del", text, oldNo: oldNo++ });
        hunk.dels++;
        oldLeft--;
      } else if (raw === "" || raw.startsWith(" ")) {
        hunk.lines.push({
          kind: "context",
          text,
          oldNo: oldNo++,
          newNo: newNo++,
        });
        oldLeft--;
        newLeft--;
      } else {
        // The backend caps a long diff mid-hunk and says so in a line of its own.
        hunk.lines.push({ kind: "note", text: raw });
        oldLeft = 0;
        newLeft = 0;
      }
      continue;
    }

    if (range) {
      file ??= open();
      oldNo = Number(range[1]);
      newNo = Number(range[3]);
      oldLeft = Number(range[2] ?? 1);
      newLeft = Number(range[4] ?? 1);
      const [first, length] = newLeft > 0 ? [newNo, newLeft] : [oldNo, oldLeft];
      hunk = {
        key: `${file.key}h${file.hunks.length}`,
        heading: range[5].trim(),
        from: first,
        to: first + Math.max(length - 1, 0),
        adds: 0,
        dels: 0,
        lines: [],
      };
      file.hunks.push(hunk);
      continue;
    }

    // difflib writes no `diff` line, so a `---` after a file's hunks opens the next.
    if (raw.startsWith("--- ")) {
      if (!file || file.hunks.length > 0) file = open();
      file.oldPath = sidePath(raw.slice(4));
      continue;
    }
    if (raw.trim() === "") continue;
    file ??= open();
    const about = told.get(file);
    if (!about) continue;
    // Outside a hunk, a `\` line is the backend saying it cut the patch here.
    if (raw.startsWith("\\")) about.other.push(noteText(raw));
    else if (raw.startsWith("+++ ")) file.path = sidePath(raw.slice(4));
    else if (raw.startsWith("new file mode ")) about.added = true;
    else if (raw.startsWith("deleted file mode ")) about.deleted = true;
    else if (raw.startsWith("old mode ")) about.modes.old = raw.slice(9);
    else if (raw.startsWith("new mode ")) about.modes.new = raw.slice(9);
    else if (/^(rename|copy) from /.test(raw)) {
      file.oldPath = unquote(raw.replace(/^\w+ from /, ""));
      if (raw.startsWith("rename")) about.renamed = true;
      else about.copied = true;
    } else if (/^(rename|copy) to /.test(raw))
      file.path = unquote(raw.replace(/^\w+ to /, ""));
    else if (/^(Binary files |GIT binary patch)/.test(raw)) about.binary = true;
    else if (
      !about.binary &&
      !/^(index|similarity index|dissimilarity index) /.test(raw)
    )
      about.other.push(raw);
  }

  for (const [each, about] of told) {
    if (about.added) each.oldPath = "";
    if (about.deleted) each.path = "";
    each.notes = notesOf(about, each.hunks);
  }
  return files;
}

/** The part of a patch about `path`, by either of its names. */
export const filesAt = (files: DiffFile[], path: string): DiffFile[] =>
  files.filter((file) => file.path === path || file.oldPath === path);
