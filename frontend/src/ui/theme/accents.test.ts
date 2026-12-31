import { describe, expect, test } from "bun:test";
import {
  ACCENT_DEFAULTS,
  ACCENT_TOKENS,
  isAccentToken,
  ON_COMMAND,
} from "./accents";

/** `ACCENT_DEFAULTS` restates hexes from tokens.css; this holds the two together. */

const CSS = await Bun.file(
  new URL("./tokens.css", import.meta.url).pathname,
).text();

/** Everything before the Paper selector is Ink's block. Anchored to a line's start, because a
 *  comment at the top of the file names the selector too. */
function blockFor(mode: "phosphor" | "paper"): string {
  const paperAt = CSS.search(/^\[data-theme="paper"\]\s*\{/m);
  expect(paperAt).toBeGreaterThan(-1);
  return mode === "phosphor" ? CSS.slice(0, paperAt) : CSS.slice(paperAt);
}

function declaredValue(
  mode: "phosphor" | "paper",
  token: string,
): string | null {
  // `--accent:` must not match `--accent-warn:`, so the boundary is explicit.
  const match = blockFor(mode).match(
    new RegExp(`--${token}\\s*:\\s*(#[0-9a-fA-F]{3,8})\\s*;`),
  );
  return match ? match[1].toLowerCase() : null;
}

describe("ACCENT_DEFAULTS mirrors tokens.css", () => {
  test("the stylesheet was actually read", () => {
    // Without this, a bad path would make every assertion below vacuous.
    expect(CSS.length).toBeGreaterThan(1000);
    expect(CSS).toContain("--accent:");
  });

  for (const mode of ["phosphor", "paper"] as const)
    for (const { token } of ACCENT_TOKENS)
      test(`${mode} · ${token}`, () => {
        expect(declaredValue(mode, token)).toBe(ACCENT_DEFAULTS[mode][token]);
      });

  test("the text on a command's highlight is the one Settings measures against", () => {
    expect(declaredValue("phosphor", "on-command")).toBe(ON_COMMAND);
    expect(declaredValue("paper", "on-command")).toBeNull();
  });

  test("the two modes genuinely differ", () => {
    // Were `blockFor` to return the same text twice, every test above would still pass.
    expect(ACCENT_DEFAULTS.phosphor.accent).not.toBe(
      ACCENT_DEFAULTS.paper.accent,
    );
    expect(declaredValue("phosphor", "accent")).not.toBe(
      declaredValue("paper", "accent"),
    );
  });
});

describe("isAccentToken", () => {
  test("accepts every listed token and nothing else", () => {
    for (const { token } of ACCENT_TOKENS)
      expect(isAccentToken(token)).toBe(true);
    for (const other of ["bg", "text", "accent-", "--accent", "accent-nope"])
      expect(isAccentToken(other)).toBe(false);
  });
});
