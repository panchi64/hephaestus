import { describe, expect, test } from "bun:test";
import { pairLines, type Range } from "./diffWords";

const cut = (line: string, ranges: Range[]): string[] =>
  ranges.map(({ from, to }) => line.slice(from, to));

describe("pairing lines", () => {
  test("an edited line meets its own new version past an inserted one", () => {
    const removed = ["const width = clamp(raw);"];
    const added = [
      "// Measured, never assumed.",
      "const width = clampWidth(raw);",
    ];
    const pairs = pairLines(removed, added);
    expect(pairs.map(({ del, add }) => [del, add])).toEqual([[0, 1]]);
    expect(cut(removed[0], pairs[0].lost)).toEqual(["clamp"]);
    expect(cut(added[1], pairs[0].gained)).toEqual(["clampWidth"]);
  });

  test("lines with little in common are left alone", () => {
    expect(
      pairLines(
        ['return <div class="overflow-hidden">{props.children}</div>;'],
        ["return ("],
      ),
    ).toEqual([]);
  });

  test("a change of indentation alone marks no words", () => {
    const [pair] = pairLines(["  return total;"], ["      return total;"]);
    expect(pair).toMatchObject({ lost: [], gained: [] });
  });

  test("neighbouring changed words read as one stretch", () => {
    const added = "the quick red fox jumps over it";
    const [pair] = pairLines(["the slow brown fox jumps over it"], [added]);
    expect(cut(added, pair.gained)).toEqual(["quick red"]);
  });

  test("words outside the Latin alphabet are whole words", () => {
    const added = "título: Año nuevo";
    const [pair] = pairLines(["título: Año viejo"], [added]);
    expect(cut(added, pair.gained)).toEqual(["nuevo"]);
  });
});

describe("costly blocks", () => {
  test("a 40,000-character line and a 5,000-line rewrite return at once", () => {
    const started = performance.now();
    expect(pairLines(["x ".repeat(20_000)], ["y ".repeat(20_000)])).toEqual([]);
    const lines = Array.from({ length: 5000 }, (_, i) => `line ${i}`);
    expect(pairLines(lines, lines)).toEqual([]);
    expect(performance.now() - started).toBeLessThan(200);
  });
});
