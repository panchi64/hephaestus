import { expect, test } from "bun:test";
import {
  backupFileName,
  exportNotes,
  groupAmount,
  groupLabel,
  isPartial,
  reportNotes,
  summarize,
} from "./groups";
import type { BackupImportReport } from "./model";

test("groups read as the rest of the app names them", () => {
  expect(groupLabel("commands")).toBe("Workflows");
  expect(groupLabel("threads")).toBe("Threads");
  expect(groupLabel("something_new")).toBe("Something new");
});

test("only a group with sizes shows one", () => {
  expect(groupAmount({ name: "threads", count: 4, size: null })).toBe("4");
  expect(groupAmount({ name: "uploads", count: 0, size: 0 })).toBe("0 · 0 B");
  expect(groupAmount({ name: "uploads", count: 2, size: 2048 })).toBe(
    "2 · 2.0 KB",
  );
});

test("a summary leaves out the empty groups", () => {
  expect(summarize({ threads: 3, commands: 1, skills: 0 })).toBe(
    "Threads 3, Workflows 1",
  );
  expect(summarize({ threads: 0 })).toBe("Nothing");
});

const CLEAN: BackupImportReport = {
  imported: { threads: 2 },
  skipped: {},
  failed: { threads: 0 },
  privateFailed: false,
  subAgentsFailed: false,
  unknown: [],
  partlyRead: [],
  movedToPrivate: 0,
  releasedPrivate: false,
};

test("a restore that brought everything says only what it did", () => {
  const notes = reportNotes(CLEAN);
  expect(notes.map((n) => n.text)).toEqual([
    "Added: Threads 2",
    "Already here: Nothing",
  ]);
  expect(isPartial(notes)).toBe(false);
});

test.each([
  [{ failed: { threads: 1 } }, "Couldn't be restored: Threads 1"],
  [{ privateFailed: true }, "Some private items couldn't be restored."],
  [{ subAgentsFailed: true }, "Some sub-agent threads couldn't be restored."],
  [{ unknown: ["notices"] }, "Not in this version, so left out: Notices"],
  [
    { partlyRead: ["threads"] },
    "Restored without details this version doesn't have: Threads",
  ],
  [{ releasedPrivate: true }, "used a file that is private here"],
])("%o makes a restore partial and is named", (change, text) => {
  const notes = reportNotes({ ...CLEAN, ...change });
  expect(isPartial(notes)).toBe(true);
  expect(notes.at(-1)?.text).toContain(text);
});

test("files that moved to the Private area are counted, and nothing is missing", () => {
  const notes = reportNotes({ ...CLEAN, movedToPrivate: 1 });
  expect(notes.at(-1)?.text).toStartWith("1 file here is now private");
  expect(isPartial(notes)).toBe(false);
});

test("an export says what memory a restore takes, and warns when this host has too little", () => {
  const file = {
    blob: new Blob(),
    opensHere: true,
    memoryNeeded: 20 * 1024 ** 3 + 1,
    answering: false,
  };
  const [fits] = exportNotes(file);
  expect(fits.text).toContain("21 GB of memory");
  expect(isPartial([fits])).toBe(false);
  const tooLarge = exportNotes({ ...file, opensHere: false });
  expect(tooLarge[0].text).toStartWith("This host can't restore");
  expect(isPartial(tooLarge)).toBe(true);
  expect(isPartial(exportNotes({ ...file, answering: true }))).toBe(true);
});

test("a backup file is named for the local day", () => {
  expect(backupFileName(new Date(2026, 0, 5, 23, 30))).toBe(
    "hephaestus-backup-2026-01-05.json",
  );
});
