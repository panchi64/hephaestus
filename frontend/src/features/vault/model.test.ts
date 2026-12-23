import { describe, expect, test } from "bun:test";
import { vaultBadge } from "./model";

describe("the vault badge", () => {
  test("a vault that was never created reads Not set up, not Locked", () => {
    expect(vaultBadge({ configured: false, locked: true }).label).toBe(
      "Not set up",
    );
  });

  test("an existing vault reads its lock", () => {
    expect(vaultBadge({ configured: true, locked: true }).label).toBe("Locked");
    expect(vaultBadge({ configured: true, locked: false }).label).toBe(
      "Unlocked",
    );
  });
});
