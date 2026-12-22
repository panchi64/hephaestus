import { expect, test } from "bun:test";
import type { Upload } from "~/features/uploads/model";
import { attachmentLabel } from "./attachmentLabel";

const upload: Upload = {
  id: "u",
  name: "notes.txt",
  mime: "text/plain",
  sizeBytes: 1,
  status: "done",
  vision: false,
  kbExcluded: false,
};

test("a file that is here goes by its name", () => {
  expect(attachmentLabel(upload, true).name).toBe("notes.txt");
});

test("a file a backup left out says so and isn't an error", () => {
  expect(attachmentLabel(undefined, true)).toEqual({
    name: "Not in this backup",
    failed: false,
  });
});

test("a list that didn't load doesn't blame the backup", () => {
  expect(attachmentLabel(undefined, false)).toEqual({
    name: "Couldn't load this file",
    failed: true,
  });
});
