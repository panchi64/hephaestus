import { expect, test } from "bun:test";
import { createRoot, createSignal, flush } from "solid-js";
import { agent } from "./__fixtures__/subagent";
import { createAskPicker } from "./askPicker";
import type { Subagent } from "./data";

function picking(ids: string[]) {
  const [asking, setAsking] = createSignal<Subagent[]>(
    ids.map((id) => agent(id)),
  );
  const { picker, dispose } = createRoot((end) => ({
    picker: createAskPicker(asking),
    dispose: end,
  }));
  flush();
  return {
    picker,
    ask: (...next: string[]) => {
      setAsking(next.map((id) => agent(id)));
      flush();
    },
    next: () => {
      picker.next();
      flush();
    },
    dispose,
  };
}

test("an ask that arrives does not take the shown one's place", () => {
  const p = picking(["b"]);
  p.ask("a", "b");
  expect(p.picker.shown()?.id).toBe("b");
  expect(p.picker.position()).toBe(2);
  p.dispose();
});

test("next goes round, and a settled ask gives way to the first left", () => {
  const p = picking(["a", "b", "c"]);
  p.next();
  expect(p.picker.shown()?.id).toBe("b");
  p.ask("a", "c");
  expect(p.picker.shown()?.id).toBe("a");
  p.next();
  p.next();
  expect(p.picker.shown()?.id).toBe("a");
  p.dispose();
});

test("one passed to with next, settled, does not take over when it asks again", () => {
  const p = picking(["a", "b"]);
  p.next();
  p.ask("a");
  expect(p.picker.shown()?.id).toBe("a");
  p.ask("a", "b");
  expect(p.picker.shown()?.id).toBe("a");
  p.dispose();
});

test("nobody asking shows nothing", () => {
  const p = picking([]);
  expect(p.picker.shown()).toBeUndefined();
  p.dispose();
});
