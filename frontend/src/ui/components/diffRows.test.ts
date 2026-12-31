import { describe, expect, test } from "bun:test";
import { markRanges, plainCode } from "./codeHighlight";
import { parseDiff } from "./diffParse";
import {
  hunkRows,
  isRenumbered,
  langOf,
  lineNumbers,
  type SplitRow,
} from "./diffRows";

const hunkOf = (...lines: string[]) => {
  const count = (marks: string) =>
    lines.filter((line) => marks.includes(line[0])).length;
  const [file] = parseDiff(
    [
      "--- a/x.ts",
      "+++ b/x.ts",
      `@@ -1,${count(" -")} +1,${count(" +")} @@`,
      ...lines,
    ].join("\n"),
  );
  return file.hunks[0];
};
const textOf = (html: string | undefined): string | undefined =>
  html
    ?.replace(/<[^>]*>/g, "")
    .replaceAll("&lt;", "<")
    .replaceAll("&gt;", ">")
    .replaceAll("&quot;", '"')
    .replaceAll("&#x27;", "'")
    .replaceAll("&amp;", "&");
const sides = (rows: SplitRow[]) =>
  rows.map(({ left, right }) => [left?.line.text, right?.line.text]);

describe("marks in highlighted code", () => {
  test("follow the text across tags and entities, and stay balanced", () => {
    const html = '<span class="k">if</span> (a &lt; b)';
    expect(markRanges(html, [{ from: 1, to: 7 }])).toBe(
      '<span class="k">i<mark>f</mark></span><mark> (a &lt;</mark> b)',
    );
  });

  test("source that looks like markup is shown and never run", () => {
    const { rows } = hunkRows(
      hunkOf("-const a = '<b>old</b>';", "+const a = '<b>new</b>';"),
      "ts",
    );
    for (const { html, line } of rows) {
      expect(html).not.toContain("<b>");
      expect(html).toContain("<mark>");
      expect(textOf(html)).toBe(line.text);
    }
    expect(plainCode('<img src="x">')).toBe("&lt;img src=&quot;x&quot;&gt;");
  });
});

describe("a hunk's rows", () => {
  test("a comment over several lines keeps its colour on each", () => {
    const { rows } = hunkRows(hunkOf(" /* one", "+two", " three */"), "ts");
    for (const { html } of rows) expect(html).toContain("hljs-comment");
  });

  test("an unknown language is still drawn", () => {
    const { rows } = hunkRows(hunkOf("+plain"), langOf("notes/LICENSE"));
    expect(rows[0].html).toBe("plain");
  });
});

describe("side by side", () => {
  test("unchanged lines are on both sides, and an edit faces its new version", () => {
    const { split } = hunkRows(
      hunkOf(
        " start",
        "-const width = clamp(raw);",
        "+// Measured, never assumed.",
        "+const width = clampWidth(raw);",
        " end",
      ),
      "ts",
    );
    expect(sides(split())).toEqual([
      ["start", "start"],
      [undefined, "// Measured, never assumed."],
      ["const width = clamp(raw);", "const width = clampWidth(raw);"],
      ["end", "end"],
    ]);
  });

  test("no line is lost or repeated, whatever the block holds", () => {
    const lines = ["-a one", "-b two", "-c three", "+c three!", "+zzz", "+yyy"];
    const { split } = hunkRows(hunkOf(...lines), "ts");
    const drawn = split().flatMap(({ left, right }) => [
      left && `-${left.line.text}`,
      right && `+${right.line.text}`,
    ]);
    expect(drawn.filter(Boolean).sort()).toEqual([...lines].sort());
  });
});

describe("line numbers in one column of code", () => {
  const numbers = (...lines: string[]) => {
    const hunk = hunkOf(...lines);
    const renumbered = isRenumbered([hunk]);
    return hunk.lines.map((line) => {
      const { old, main } = lineNumbers(line, renumbered);
      return [old, main];
    });
  };

  test("a line that kept its number shows it once", () => {
    expect(numbers(" a", "-b", "+B", " c")).toEqual([
      [undefined, 1],
      [undefined, 2],
      [undefined, 2],
      [undefined, 3],
    ]);
  });

  test("the old number appears only once the lines have shifted", () => {
    expect(numbers(" a", "+new", " b", "-c", " d")).toEqual([
      [undefined, 1],
      [undefined, 2],
      [2, 3],
      [3, undefined],
      [undefined, 4],
    ]);
  });

  test("a deleted file is numbered by what it was", () => {
    expect(numbers("-a", "-b")).toEqual([
      [undefined, 1],
      [undefined, 2],
    ]);
  });
});

test("a file's language comes from its extension, or its whole name", () => {
  expect(langOf("src/a.test.tsx")).toBe("tsx");
  expect(langOf("deploy/Dockerfile")).toBe("Dockerfile");
  expect(langOf(".gitignore")).toBe(".gitignore");
});
