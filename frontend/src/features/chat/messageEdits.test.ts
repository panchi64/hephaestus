import { afterAll, beforeEach, expect, test } from "bun:test";
import { messageEdit } from "./messageEdits";
import { fileDrafts } from "./threadDrafts";

const real = globalThis.localStorage;
const stored = new Map<string, string>();
beforeEach(() => {
  stored.clear();
  Object.assign(globalThis, {
    localStorage: {
      getItem: (key: string) => stored.get(key) ?? null,
      setItem: (key: string, value: string) => void stored.set(key, value),
      removeItem: (key: string) => void stored.delete(key),
    },
  });
});
afterAll(() => {
  Object.assign(globalThis, { localStorage: real });
});

test("an edit waits with its own message, in its own thread", () => {
  fileDrafts("e1", "ordinary");
  fileDrafts("e2", "ordinary");
  messageEdit("e1", "m1").keep("half typed");
  messageEdit("e1", "m2").keep("another");
  expect(messageEdit("e1", "m1").text).toBe("half typed");
  expect(messageEdit("e2", "m1").text).toBeNull();

  messageEdit("e1", "m1").keep(null);
  expect(messageEdit("e1", "m1").text).toBeNull();
  expect(messageEdit("e1", "m2").text).toBe("another");
  messageEdit("e1", "m2").keep(null);
  expect(stored.size).toBe(0);
});

test("one accepted after the operator left clears the thread it was typed in", () => {
  fileDrafts("e3", "ordinary");
  messageEdit("e3", "m1").keep("sent");
  const sent = messageEdit("e3", "m1");
  messageEdit("e4", "m1").keep("another thread's");
  sent.keep(null);
  expect(messageEdit("e3", "m1").text).toBeNull();
  expect(messageEdit("e4", "m1").text).toBe("another thread's");
});

test("a private thread's edit never reaches disk, even one moved in later", () => {
  fileDrafts("e5", "private");
  messageEdit("e5", "m1").keep("secret");
  fileDrafts("e6", "ordinary");
  messageEdit("e6", "m1").keep("soon secret");
  fileDrafts("e6", "private");
  expect(JSON.stringify([...stored])).not.toContain("secret");
  expect(messageEdit("e5", "m1").text).toBe("secret");
  expect(messageEdit("e6", "m1").text).toBe("soon secret");
});
