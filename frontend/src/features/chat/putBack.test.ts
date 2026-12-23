import { describe, expect, test } from "bun:test";
import { putBackDetail, putBackRows, putBackSummary } from "./putBack";

test("putting one file back says what is lost", () => {
  expect(putBackDetail("modified")).toContain("is overwritten");
  expect(putBackDetail("added")).toContain("putting it back deletes it");
});

describe("putBackRows", () => {
  test("a file the turn made is deleted, the rest restored", () => {
    const rows = putBackRows({
      projects: [
        {
          projectId: "p1",
          name: "work",
          files: [
            { path: "made.py", status: "added" },
            { path: "app.py", status: "modified" },
            { path: "gone.py", status: "deleted" },
          ],
        },
      ],
    });
    expect(rows.map((r) => [r.path, r.mark.label])).toEqual([
      ["made.py", "Delete"],
      ["app.py", "Restore"],
      ["gone.py", "Restore"],
    ]);
  });
});

describe("putBackSummary", () => {
  test("names the files left because they changed since", () => {
    expect(putBackSummary({ reverted: 1, skipped: [] })).toBe(
      "Put back 1 file.",
    );
    expect(
      putBackSummary({
        reverted: 2,
        skipped: [{ projectId: "p1", path: "notes.md", reason: "edited" }],
      }),
    ).toBe("Put back 2 files. Left 1 that changed since: notes.md.");
  });
});
