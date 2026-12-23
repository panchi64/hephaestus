import { expect, test } from "bun:test";
import { isBlankOrWhole } from "./model";

test("an optional number field takes a whole number or nothing", () => {
  for (const raw of ["", "  ", "32768", " 4 "])
    expect(isBlankOrWhole(raw)).toBe(true);
  // Each of these would otherwise be stored as no context window at all.
  for (const raw of ["32k", "32,768", "0", "-1", "1.5"])
    expect(isBlankOrWhole(raw)).toBe(false);
});
