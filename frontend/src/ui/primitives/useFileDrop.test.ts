import { expect, test } from "bun:test";
import { dropped } from "./useFileDrop";

const file = (name: string): File => new File(["x"], name);

/** A drop of `things`, a name ending in "/" being a folder. */
const drop = (...things: string[]): DataTransfer =>
  ({
    files: things.map((t) => file(t.replace("/", ""))),
    items: things.map((t) => ({
      kind: "file",
      webkitGetAsEntry: () => ({ isDirectory: t.endsWith("/") }),
    })),
  }) as unknown as DataTransfer;

test("a dropped folder is told apart and never taken for a file", () => {
  const { files, folder } = dropped(drop("a.png", "Pictures/", "b.png"));
  expect(files.map((f) => f.name)).toEqual(["a.png", "b.png"]);
  expect(folder).toBe(true);
});

test("files alone hold no folder, and an empty drop holds nothing", () => {
  expect(dropped(drop("a.png")).folder).toBe(false);
  expect(dropped(null)).toEqual({ files: [], folder: false });
});
