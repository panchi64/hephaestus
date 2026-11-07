import { describe, expect, test } from "bun:test";
import { nextPermissionLevel, parsePermissionLevel } from "./model";

describe("nextPermissionLevel — the composer's Shift+Tab cycle", () => {
  test("walks the list in its declared order", () => {
    expect(nextPermissionLevel("plan")).toBe("auto");
  });

  test("never lands on full — it wraps past it to the strictest level", () => {
    // The widest level is reachable only by naming it; a reflex keystroke must not be
    // how a thread gets there.
    expect(nextPermissionLevel("auto")).toBe("plan");
  });

  test("from full, the cycle leaves to the strictest level", () => {
    expect(nextPermissionLevel("full")).toBe("plan");
  });
});

describe("parsePermissionLevel — the word `/level` is given", () => {
  test("accepts an id", () => {
    expect(parsePermissionLevel("full")).toBe("full");
  });

  test("accepts the label the control shows, in any case", () => {
    expect(parsePermissionLevel("Plan only")).toBe("plan");
    expect(parsePermissionLevel("  full ACCESS ")).toBe("full");
  });

  test("an id in capitals is still the id", () => {
    expect(parsePermissionLevel("PLAN")).toBe("plan");
  });

  test("anything else is null, the old names included", () => {
    expect(parsePermissionLevel("everything")).toBeNull();
    expect(parsePermissionLevel("yolo")).toBeNull();
    expect(parsePermissionLevel("")).toBeNull();
  });
});
