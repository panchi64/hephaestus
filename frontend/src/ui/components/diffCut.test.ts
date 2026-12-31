import { expect, test } from "bun:test";
import { firstLines } from "./diffCut";
import { parseDiff } from "./diffParse";

const rewrite = (dels: number, adds: number, name = "x"): string =>
  [
    `--- a/${name}`,
    `+++ b/${name}`,
    `@@ -1,${dels + 1} +1,${adds + 1} @@`,
    " top",
    ...Array.from({ length: dels }, (_, i) => `-old ${i}`),
    ...Array.from({ length: adds }, (_, i) => `+new ${i}`),
    "",
  ].join("\n");
const kinds = (diff: string, most: number) => {
  const { files, left } = firstLines(parseDiff(diff), most);
  const lines = files.flatMap(({ hunks }) => hunks.flatMap((h) => h.lines));
  const count = (kind: string) => lines.filter((l) => l.kind === kind).length;
  return { dels: count("del"), adds: count("add"), notes: count("note"), left };
};

test("a diff that fits is the same one", () => {
  const files = parseDiff(rewrite(3, 3));
  expect(firstLines(files, 7)).toEqual({ files, left: 0 });
});

test("a cut inside a rewritten block shows both of its sides", () => {
  expect(kinds(rewrite(100, 100), 21)).toEqual({
    dels: 10,
    adds: 10,
    notes: 1,
    left: 180,
  });
});

test("a short side leaves its room to the longer one's start", () => {
  expect(kinds(rewrite(2, 100), 21)).toMatchObject({
    dels: 2,
    adds: 18,
    notes: 0,
  });
});

test("a run of one kind is cut where the room ends", () => {
  expect(kinds(rewrite(100, 0), 21)).toMatchObject({ dels: 20, left: 80 });
  expect(kinds(rewrite(0, 100), 21)).toMatchObject({ adds: 20, left: 80 });
});

test("later files wait, and every line left out is counted", () => {
  const diff = rewrite(5, 5) + rewrite(5, 5, "y");
  const { files, left } = firstLines(parseDiff(diff), 11);
  expect(files.map(({ path }) => path)).toEqual(["x"]);
  expect(left).toBe(11);
});

test("nothing is drawn past a gap, however lopsided the block before it", () => {
  const lopsided = [
    "--- a/x",
    "+++ b/x",
    "@@ -1,200 +1,60 @@",
    ...Array.from({ length: 150 }, (_, i) => `-old ${i}`),
    ...Array.from({ length: 10 }, (_, i) => `+new ${i}`),
    ...Array.from({ length: 50 }, (_, i) => ` same ${i}`),
    "@@ -300,2 +160,2 @@",
    " after",
    " it",
  ].join("\n");
  const { files, left } = firstLines(parseDiff(lopsided), 100);
  const lines = files.flatMap(({ hunks }) => hunks.flatMap((h) => h.lines));
  expect(files[0].hunks).toHaveLength(1);
  expect(lines.filter(({ kind }) => kind === "del")).toHaveLength(90);
  expect(lines.at(-1)).toMatchObject({ kind: "add", text: "new 9" });
  expect(left).toBe(60 + 50 + 2);
});
