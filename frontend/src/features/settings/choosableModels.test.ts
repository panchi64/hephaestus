import { expect, test } from "bun:test";
import { choosableKey, moved, withRestored } from "./model";

test("an endpoint moves past its neighbor in the chain as it stands", () => {
  expect(moved(["a", "b", "c"], "c", -1)).toEqual(["a", "c", "b"]);
  expect(moved(["a", "b", "c"], "a", 1)).toEqual(["b", "a", "c"]);
  expect(moved(["a", "b"], "a", -1)).toEqual(["a", "b"]);
  expect(moved(["a", "b"], "b", 1)).toEqual(["a", "b"]);
  // Removed meanwhile.
  expect(moved(["a", "b"], "gone", 1)).toEqual(["a", "b"]);
});

const entry = (model: string, note = "") => ({ endpointId: "e", model, note });

test("Undo brings back only its own removal, where it was", () => {
  const list = [entry("ccc", "edited since")];
  expect(withRestored(list, entry("aaa"), 0, choosableKey)).toEqual([
    entry("aaa"),
    entry("ccc", "edited since"),
  ]);
});

test("Undo leaves an entry added again meanwhile as it is", () => {
  const list = [entry("aaa", "new note")];
  expect(withRestored(list, entry("aaa", "old note"), 0, choosableKey)).toEqual(
    list,
  );
});
