import { beforeEach, describe, expect, test } from "bun:test";

const store = new Map<string, string>();
(globalThis as { localStorage?: unknown }).localStorage = {
  getItem: (key: string) => store.get(key) ?? null,
  setItem: (key: string, value: string) => void store.set(key, value),
  removeItem: (key: string) => void store.delete(key),
};

const {
  clampWidth,
  panelWidth,
  resetPanelWidth,
  setAvailableWidth,
  setPanelWidth,
} = await import("./viewportWidth");

beforeEach(() => {
  setAvailableWidth(3000);
  resetPanelWidth();
});

describe("the panel's width", () => {
  test("has a floor and a ceiling", () => {
    expect(clampWidth(100)).toBe(420);
    expect(clampWidth(5000)).toBe(1200);
  });

  test("leaves the transcript its share of the row", () => {
    setAvailableWidth(1600);
    expect(clampWidth(5000)).toBe(1120);
  });

  test("gives way below its own minimum on a row too narrow for both", () => {
    setAvailableWidth(880);
    expect(clampWidth(600)).toBe(400);
    setAvailableWidth(500);
    expect(clampWidth(600)).toBe(320);
  });

  test("a narrow row doesn't trim the stored preference", () => {
    setPanelWidth(900);
    setAvailableWidth(1000);
    expect(panelWidth()).toBe(520);
    setAvailableWidth(3000);
    expect(panelWidth()).toBe(900);
  });

  test("resets to the default", () => {
    setPanelWidth(900);
    resetPanelWidth();
    expect(panelWidth()).toBe(480);
  });
});
