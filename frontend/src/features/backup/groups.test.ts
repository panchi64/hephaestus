import { expect, test } from "bun:test";
import { backupFileName, groupAmount, groupLabel, summarize } from "./groups";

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

test("a backup file is named for the local day", () => {
  expect(backupFileName(new Date(2026, 0, 5, 23, 30))).toBe(
    "hephaestus-backup-2026-01-05.json",
  );
});
