import { describe, expect, test } from "bun:test";
import { filesAt, parseDiff } from "./diffParse";

/** What `git diff -M` prints for one change of each awkward kind. */
const GIT = [
  "diff --git a/a b.txt b/a b.txt",
  "index 19856a1..cfc5bc6 100644",
  "--- a/a b.txt\t",
  "+++ b/a b.txt\t",
  "@@ -1,3 +1,3 @@ def outer():",
  " one",
  "--- two",
  " three",
  "+++ four",
  "diff --git a/bin b/bin",
  "index bdc955b..8835708 100644",
  "Binary files a/bin and b/bin differ",
  'diff --git "a/caf\\303\\251.txt" "b/caf\\303\\251.txt"',
  "index 587be6b..975fbec 100644",
  '--- "a/caf\\303\\251.txt"',
  '+++ "b/caf\\303\\251.txt"',
  "@@ -1 +1 @@",
  "-x",
  "+y",
  "diff --git a/gone.txt b/gone.txt",
  "deleted file mode 100644",
  "index b023018..0000000",
  "--- a/gone.txt",
  "+++ /dev/null",
  "@@ -1 +0,0 @@",
  "-bye",
  "diff --git a/old.txt b/new name.txt",
  "similarity index 100%",
  "rename from old.txt",
  "rename to new name.txt",
  "diff --git a/nl.txt b/nl.txt",
  "index 0a207c0..422c2b7 100644",
  "--- a/nl.txt",
  "+++ b/nl.txt",
  "@@ -1,2 +1,2 @@",
  " a",
  "-b",
  "\\ No newline at end of file",
  "+b",
  "diff --git a/run.sh b/run.sh",
  "old mode 100644",
  "new mode 100755",
  "diff --git a/fresh.txt b/fresh.txt",
  "new file mode 100644",
  "index 0000000..e69de29",
  "",
].join("\n");

const files = parseDiff(GIT);
const at = (path: string) => {
  const [file] = filesAt(files, path);
  if (!file) throw new Error(`no ${path}`);
  return file;
};

describe("git's own output", () => {
  test("splits into its files, whatever their names hold", () => {
    expect(files.map(({ path, oldPath }) => path || oldPath)).toEqual([
      "a b.txt",
      "bin",
      "café.txt",
      "gone.txt",
      "new name.txt",
      "nl.txt",
      "run.sh",
      "fresh.txt",
    ]);
  });

  test("a line that begins like a file header stays a line, with its number", () => {
    const [hunk] = at("a b.txt").hunks;
    expect(hunk.lines).toEqual([
      { kind: "context", text: "one", oldNo: 1, newNo: 1 },
      { kind: "del", text: "-- two", oldNo: 2 },
      { kind: "context", text: "three", oldNo: 3, newNo: 2 },
      { kind: "add", text: "++ four", newNo: 3 },
    ]);
    expect(hunk).toMatchObject({
      heading: "def outer():",
      from: 1,
      to: 3,
      adds: 1,
      dels: 1,
    });
  });

  test("a renamed file is found by either name", () => {
    expect(at("old.txt")).toBe(at("new name.txt"));
    expect(at("old.txt").notes).toEqual([
      "Renamed, with nothing else changed.",
    ]);
  });

  test("a deletion has no new path and counts its old lines", () => {
    expect(at("gone.txt")).toMatchObject({ path: "", oldPath: "gone.txt" });
    expect(at("gone.txt").hunks[0]).toMatchObject({ from: 1, to: 1, dels: 1 });
  });

  test("a note on a line belongs to neither side and ends nothing", () => {
    expect(at("nl.txt").hunks[0].lines.map(({ kind }) => kind)).toEqual([
      "context",
      "del",
      "note",
      "add",
    ]);
  });

  test("a change with no text to compare says what it was", () => {
    expect(at("bin").notes).toEqual([
      "Not a text file, so there is nothing to compare.",
    ]);
    expect(at("run.sh").notes).toEqual(["Can now be run as a program."]);
    expect(at("fresh.txt").notes).toEqual(["An empty file."]);
  });
});

describe("other sources", () => {
  test("difflib's files have no header line of their own", () => {
    const two = parseDiff(
      "--- a/one.md\n+++ b/one.md\n@@ -1 +1 @@\n-a\n+b\n--- /dev/null\n+++ b/two.md\n@@ -0,0 +1,2 @@\n+c\n+\n",
    );
    expect(two.map(({ path }) => path)).toEqual(["one.md", "two.md"]);
    expect(two[1].hunks[0].adds).toBe(2);
  });

  test("a diff the backend cut short ends in its note", () => {
    const [file] = parseDiff(
      "--- a/x\n+++ b/x\n@@ -1,9 +1,9 @@\n a\n-b\n\\ The rest of the change is cut; the diff runs 90,000 characters.\n",
    );
    expect(file.hunks[0].lines.at(-1)).toEqual({
      kind: "note",
      text: "The rest of the change is cut; the diff runs 90,000 characters.",
    });
  });

  test("a diff cut after a file with no hunks still says it was cut", () => {
    const cut =
      "\\ The rest of the change is cut; the diff runs 90,000 characters.";
    const header = "diff --git a/x.png b/x.png";
    const said =
      "The rest of the change is cut; the diff runs 90,000 characters.";
    const notes = (...lines: string[]) =>
      parseDiff([header, ...lines, cut].join("\n"))[0].notes;
    expect(notes("Binary files a/x.png and b/x.png differ")).toEqual([
      said,
      "Not a text file, so there is nothing to compare.",
    ]);
    expect(notes()).toEqual([said]);
  });

  test("a hunk that counts more lines than it has doesn't swallow the next", () => {
    const [file] = parseDiff(
      "--- a/x\n+++ b/x\n@@ -1,4 +1,4 @@\n a\fb\n-c\n+d\n@@ -30 +30 @@\n-e\n+f\n",
    );
    expect(file.notes).toEqual([]);
    expect(file.hunks.map(({ lines }) => lines.length)).toEqual([3, 2]);
    expect(file.hunks[1].lines[0]).toMatchObject({ text: "e", oldNo: 30 });
  });

  test("no text is no files", () => {
    expect(parseDiff("")).toEqual([]);
  });

  test("a context line whose trailing space was stripped still counts", () => {
    const [file] = parseDiff("--- a/x\n+++ b/x\n@@ -1,3 +1,3 @@\n a\n\n-b\n+c");
    expect(file.hunks[0].lines.map(({ kind }) => kind)).toEqual([
      "context",
      "context",
      "del",
      "add",
    ]);
  });
});
