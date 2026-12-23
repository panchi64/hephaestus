import { afterEach, beforeEach, expect, test } from "bun:test";
import { createRoot, createSignal, flush } from "solid-js";
import { loadDraft } from "~/ui";
import type { InboxItem } from "./inbox";
import { createReturningRecall } from "./returningRecall";

const realStorage = globalThis.localStorage;

beforeEach(() => {
  const stored = new Map<string, string>();
  Object.assign(globalThis, {
    localStorage: {
      getItem: (k: string) => stored.get(k) ?? null,
      setItem: (k: string, v: string) => stored.set(k, v),
      removeItem: (k: string) => stored.delete(k),
    },
  });
});

afterEach(() => {
  Object.assign(globalThis, { localStorage: realStorage });
});

const queued = { id: "q1", text: "Mend it", source: "operator" } as InboxItem;

/** An edit open in thread `a`, with `typed` in place of the queued text. */
function editing(typed: string) {
  const [items, setItems] = createSignal<InboxItem[]>([queued]);
  const [key, setKey] = createSignal("chat:a");
  const holds: boolean[] = [];
  const { recall, dispose } = createRoot((end) => ({
    recall: createReturningRecall({
      draftKey: key,
      items,
      editQueued: () => {},
      holdQueued: (_, held) => holds.push(held),
    }),
    dispose: end,
  }));
  flush();
  recall.api.step("older");
  flush();
  expect(recall.api.draft()).toBe("Mend it");
  recall.api.write(typed);
  flush();
  return { recall, setItems, setKey, holds, dispose };
}

test("switching threads returns the edit to the thread it was opened in", () => {
  const e = editing("Mend it with slate");
  e.setKey("chat:b");
  flush();
  e.recall.leave();
  flush();
  expect(e.recall.api.draft()).toBeNull();
  expect(e.holds.at(-1)).toBe(false);
  expect(loadDraft("chat:a")).toBe("Mend it with slate");
  expect(loadDraft("chat:b")).toBe("");
  e.dispose();
});

test("so does the inbox emptying first, and the text comes back once", () => {
  const e = editing("Mend it with slate");
  e.setKey("chat:b");
  e.setItems([]);
  flush();
  e.recall.leave();
  flush();
  expect(loadDraft("chat:a")).toBe("Mend it with slate");
  expect(loadDraft("chat:b")).toBe("");
  e.dispose();
});

test("leaving the room returns it too", async () => {
  const e = editing("Mend it with slate");
  e.dispose();
  await Promise.resolve();
  expect(loadDraft("chat:a")).toBe("Mend it with slate");
});

test("an emptied or unchanged edit, or one the operator ended, leaves nothing behind", () => {
  for (const typed of ["", "Mend it"]) {
    const same = editing(typed);
    same.recall.leave();
    same.dispose();
  }
  const saved = editing("Mend it with slate");
  saved.recall.api.save();
  saved.recall.leave();
  saved.dispose();
  const dropped = editing("Mend it with tin");
  dropped.recall.api.cancel();
  dropped.recall.leave();
  dropped.dispose();
  expect(loadDraft("chat:a")).toBe("");
});
