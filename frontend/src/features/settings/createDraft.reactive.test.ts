import { expect, test } from "bun:test";
import { createSignal, flush, mapArray } from "solid-js";
import { createDraft } from "./createDraft";
import { choosableKey, type ChoosableModel } from "./model";

test("a refetch that replaces the settings keeps what was typed", () => {
  const [settings, setSettings] = createSignal({ warn: "75", other: false });
  const draft = createDraft(() => settings().warn);
  draft.set("61");
  flush();

  setSettings({ warn: "75", other: true });
  flush();
  expect(draft.value()).toBe("61");
  expect(draft.dirty()).toBe(true);

  setSettings({ warn: "80", other: true });
  flush();
  expect(draft.value()).toBe("80");
  expect(draft.dirty()).toBe(false);
});

test("saving one row's note keeps another row's half-typed one", () => {
  const entry = (model: string, note: string): ChoosableModel => ({
    endpointId: "e",
    model,
    note,
    id: model,
    available: true,
    local: true,
  });
  const [list, setList] = createSignal([entry("a", "one"), entry("b", "two")]);
  const rows = mapArray(list, (row) => createDraft(() => row().note), {
    keyed: choosableKey,
  });
  rows()[1].set("half typed");
  flush();

  setList([entry("a", "changed"), entry("b", "two")]);
  flush();
  expect(rows()[0].value()).toBe("changed");
  expect(rows()[1].value()).toBe("half typed");
});
