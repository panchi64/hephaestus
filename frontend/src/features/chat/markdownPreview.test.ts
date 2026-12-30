import { describe, expect, test } from "bun:test";
import {
  markdownPreview,
  reportPreview,
  withoutStrong,
} from "./markdownPreview";

test.each([
  ["**Found it:** in **config**.", "Found it: in config."],
  [
    "Searching `src/**/*.ts` for `run(**kwargs)`",
    "Searching `src/**/*.ts` for `run(**kwargs)`",
  ],
  [
    "Reading src/**/*.ts for **all** of it",
    "Reading src/**/*.ts for all of it",
  ],
])("withoutStrong(%j)", (text, plain) => {
  expect(withoutStrong(text)).toBe(plain);
});

describe("reportPreview", () => {
  test("leaves out the heading that names the agent", () => {
    expect(
      reportPreview(
        "`finder` (NAXĒ-12 · Kourai, explorer): done.\n\nThree helpers.",
      ),
    ).toBe("Three helpers.");
  });

  test("says how it ended when it did not finish", () => {
    expect(reportPreview("`finder`: blocked.\n\nWhich folder?")).toBe(
      "blocked · Which folder?",
    );
    expect(reportPreview("`finder`: failed.")).toBe("failed");
  });

  test("previews a message that has no heading", () => {
    expect(reportPreview("**Look** at `app.py`")).toBe("Look at app.py");
  });
});

describe("markdownPreview", () => {
  test("strips a heading marker", () => {
    expect(markdownPreview("## Findings\n\nBody")).toBe("Findings");
  });

  test("strips emphasis, code and links", () => {
    expect(
      markdownPreview("**Summary:** see `app.py` and [the docs](http://x)"),
    ).toBe("Summary: see app.py and the docs");
  });

  test("skips rules and fences to the first line with text", () => {
    expect(markdownPreview("---\n```\nconst a = 1;")).toBe("const a = 1;");
  });

  test("keeps the underscores of a snake_case word", () => {
    expect(markdownPreview("- renamed foo_bar_baz")).toBe(
      "renamed foo_bar_baz",
    );
  });

  test("is undefined for blank text", () => {
    expect(markdownPreview("\n  \n")).toBeUndefined();
  });
});
