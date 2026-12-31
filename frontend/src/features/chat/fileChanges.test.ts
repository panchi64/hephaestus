import { describe, expect, test } from "bun:test";
import type { FileChange } from "./data";
import {
  changeWord,
  emptyDiffNote,
  isLargeDiff,
  riskGroups,
} from "./fileChanges";

const file = (over: Partial<FileChange>): FileChange => ({
  path: "src/a.ts",
  oldPath: null,
  status: "modified",
  insertions: 1,
  deletions: 1,
  binary: false,
  category: "code",
  risk: "normal",
  reason: "Source change.",
  ...over,
});

test("a status is a whole word, known or not", () => {
  expect(changeWord("type-changed").word).toBe("Type changed");
  expect(changeWord("submodule_moved")).toEqual({
    word: "Submodule moved",
    tone: "dim",
  });
});

test("a diff is large by its lines or because a tool wrote it", () => {
  expect(isLargeDiff(file({ insertions: 300, deletions: 100 }))).toBe(false);
  expect(isLargeDiff(file({ insertions: 300, deletions: 101 }))).toBe(true);
  for (const path of ["bun.lock", "web/package-lock.json", "a/x.min.js"])
    expect(isLargeDiff(file({ path }))).toBe(true);
  expect(isLargeDiff(file({ path: "src/lock.ts" }))).toBe(false);
  expect(isLargeDiff(file({ path: "x.lock", binary: true }))).toBe(false);
});

test("an empty diff says why, and calls a file unchanged only when it is", () => {
  const note = (over: Partial<Parameters<typeof emptyDiffNote>[0]>): string =>
    emptyDiffNote({
      status: "modified",
      reverted: false,
      revertible: true,
      ...over,
    });
  expect(note({ reverted: true })).toStartWith("The file is as it was");
  expect(note({})).toStartWith("The file is as it was");
  expect(note({ status: "deleted", revertible: false })).toStartWith("No copy");
  expect(note({ status: "deleted" })).toStartWith("There is no text");
  expect(note({ status: "added" })).toStartWith("There is no text");
});

describe("risk groups", () => {
  test("keep the order the files came in", () => {
    const files = [
      file({ path: "z", risk: "high" }),
      file({ path: "b" }),
      file({ path: "a" }),
    ];
    expect(
      riskGroups(files).map(({ risk, files }) => [
        risk,
        files.map(({ path }) => path),
      ]),
    ).toEqual([
      ["high", ["z"]],
      ["normal", ["b", "a"]],
    ]);
  });
});
