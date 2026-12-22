import { describe, expect, test } from "bun:test";
import { leavesView } from "./useUnsavedGuard";

describe("a page", () => {
  const page = (from: string, to: string) => leavesView(from, to, false);

  test("is left by another path or another view of the same one", () => {
    expect(page("/skills/a", "/skills")).toBe(true);
    expect(page("/skills?tab=files", "/skills?tab=body")).toBe(true);
    expect(page("/skills/a", "/skills/a#notes")).toBe(false);
  });

  test("stays put while the settings dialog opens, switches or closes over it", () => {
    expect(page("/skills/a", "/skills/a?settings=models")).toBe(false);
    expect(
      page("/a?settings=models", "/a?settings=models&models=endpoints"),
    ).toBe(false);
    expect(page("/a?settings=models&models=endpoints", "/a")).toBe(false);
    expect(page("/a?settings=models", "/b")).toBe(true);
  });
});

describe("a pane in the settings dialog", () => {
  const pane = (from: string, to: string) => leavesView(from, to, true);

  test("is left by a section switch, a tab switch or closing the dialog", () => {
    expect(pane("/a?settings=models", "/a?settings=agents")).toBe(true);
    expect(
      pane("/a?settings=models", "/a?settings=models&models=endpoints"),
    ).toBe(true);
    expect(pane("/a?settings=models", "/a")).toBe(true);
    expect(pane("/a?settings=models", "/a?settings=models")).toBe(false);
  });
});
