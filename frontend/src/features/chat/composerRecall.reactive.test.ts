import { expect, test } from "bun:test";
import { createRoot, createSignal, flush } from "solid-js";
import { createComposerRecall } from "./composerRecall";
import type { InboxItem } from "./inbox";

const queued = (id: string, text: string): InboxItem => ({
  id,
  text,
  source: "operator",
  sender: null,
  held: false,
  turn: false,
  notice: null,
  queuedAt: "",
});

function room(...start: InboxItem[]) {
  const [items, setItems] = createSignal(start);
  const holds: [string, boolean][] = [];
  const edits: [string, string][] = [];
  const stashed: string[] = [];
  const { recall, dispose } = createRoot((end) => ({
    recall: createComposerRecall({
      items,
      editQueued: (id, text) => edits.push([id, text]),
      holdQueued: (id, held) => holds.push([id, held]),
      stash: (text) => stashed.push(text),
    }),
    dispose: end,
  }));
  flush();
  return { recall, setItems, holds, edits, stashed, dispose };
}

test("ArrowUp shows the newest queued message and holds it", () => {
  const r = room(queued("q1", "first"), queued("q2", "second"));
  expect(r.recall.step("older")).toBe(true);
  flush();
  expect(r.recall.draft()).toBe("second");
  expect(r.holds).toEqual([["q2", true]]);
  r.dispose();
});

test("walking on moves the hold with it, and past the newest lets go", () => {
  const r = room(queued("q1", "first"), queued("q2", "second"));
  r.recall.step("older");
  flush();
  r.recall.step("older");
  flush();
  expect(r.recall.draft()).toBe("first");
  expect(r.holds).toEqual([
    ["q2", true],
    ["q2", false],
    ["q1", true],
  ]);
  r.recall.step("newer");
  flush();
  r.recall.step("newer");
  flush();
  expect(r.recall.draft()).toBeNull();
  expect(r.holds.at(-1)).toEqual(["q2", false]);
  r.dispose();
});

test("a save in the same tick as the last keystroke saves that keystroke", () => {
  const r = room(queued("q1", "first"));
  r.recall.step("older");
  flush();
  r.recall.write("first, revised");
  r.recall.save();
  flush();
  expect(r.edits).toEqual([["q1", "first, revised"]]);
  expect(r.holds.at(-1)).toEqual(["q1", false]);
  expect(r.recall.draft()).toBeNull();
  r.dispose();
});

test("a message that leaves the inbox hands the typed text back and is still released", async () => {
  const r = room(queued("q1", "first"));
  r.recall.step("older");
  flush();
  r.recall.write("first, revised");
  flush();
  r.setItems([]);
  await new Promise((resolve) => setTimeout(resolve, 0));
  expect(r.stashed).toEqual(["first, revised"]);
  expect(r.recall.draft()).toBeNull();
  expect(r.holds).toEqual([
    ["q1", true],
    ["q1", false],
  ]);
  r.dispose();
  expect(r.holds).toHaveLength(2);
});

test("leaving the room releases the message", () => {
  const r = room(queued("q1", "first"));
  r.recall.step("older");
  flush();
  r.dispose();
  expect(r.holds.at(-1)).toEqual(["q1", false]);
});
