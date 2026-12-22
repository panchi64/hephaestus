import { afterAll, beforeEach, expect, test } from "bun:test";

const real = globalThis.localStorage;
const store = new Map<string, string>([
  ["heph.chat.viewer.scroll", '{"s1:s1::diary/2026.md":40}'],
]);
Object.assign(globalThis, {
  localStorage: {
    getItem: (key: string) => store.get(key) ?? null,
    setItem: (key: string, value: string) => void store.set(key, value),
    removeItem: (key: string) => void store.delete(key),
  },
});

const { forgetStoredScroll, recallScroll, rememberScroll } =
  await import("./scrollMemory");
const clearedAtLoad = store.size === 0;

const onDisk = (): string => JSON.stringify([...store]);

beforeEach(() => store.clear());
afterAll(() => {
  Object.assign(globalThis, { localStorage: real });
});

test("positions an earlier build stored are dropped at load", () => {
  expect(clearedAtLoad).toBe(true);
});

test("a private thread's position is remembered and its path is not stored", () => {
  rememberScroll("s2:s2::diary/may.md", 120, false);
  expect(recallScroll("s2:s2::diary/may.md")).toBe(120);
  expect(onDisk()).not.toContain("diary");
});

test("an ordinary thread's position is stored, until a thread goes private", () => {
  rememberScroll("s3:s3::src/roof.ts", 80, true);
  expect(onDisk()).toContain("src/roof.ts");
  expect(recallScroll("s3:s3::src/roof.ts")).toBe(80);
  forgetStoredScroll();
  expect(onDisk()).not.toContain("src/roof.ts");
});
