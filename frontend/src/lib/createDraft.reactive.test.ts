import { expect, test } from "bun:test";
import { createSignal, flush, mapArray } from "solid-js";
import { createDraft, fieldsAfterSave } from "./createDraft";

test("a stored change reaches a field with nothing typed, and leaves a typed one", () => {
  const [settings, setSettings] = createSignal({ warn: "75", other: false });
  const draft = createDraft(() => settings().warn);

  setSettings({ warn: "80", other: true });
  flush();
  expect(draft.value()).toBe("80");
  expect(draft.dirty()).toBe(false);

  draft.set("61");
  flush();
  setSettings({ warn: "80", other: false });
  flush();
  expect(draft.value()).toBe("61");

  setSettings({ warn: "90", other: false });
  flush();
  expect(draft.value()).toBe("61");
  expect(draft.dirty()).toBe(true);

  draft.set("90");
  flush();
  expect(draft.dirty()).toBe(false);
});

// The refetch lands before or after the save answers, depending on which is quicker.
for (const refetchFirst of [true, false]) {
  const when = refetchFirst ? "before" : "after";

  test(`text typed during a save stays, with the refetch ${when} the answer`, () => {
    const [stored, setStored] = createSignal("250");
    const draft = createDraft(stored);
    draft.set("300");
    flush();
    draft.set("3000");
    flush();

    if (refetchFirst) setStored("300");
    flush();
    draft.keep("300", "300");
    flush();
    setStored("300");
    flush();
    expect(draft.value()).toBe("3000");
    expect(draft.dirty()).toBe(true);
  });

  test(`a field left alone takes what was stored, with the refetch ${when} the answer`, () => {
    const [stored, setStored] = createSignal("");
    const draft = createDraft(stored);
    draft.set(" My Name ");
    flush();

    if (refetchFirst) setStored("my-name");
    flush();
    draft.keep("my-name", "My Name");
    flush();
    setStored("my-name");
    flush();
    expect(draft.value()).toBe("my-name");
    expect(draft.dirty()).toBe(false);
  });
}

test("saving one row keeps another row's half-typed text", () => {
  const [list, setList] = createSignal([
    { id: "a", note: "one" },
    { id: "b", note: "two" },
  ]);
  const rows = mapArray(list, (row) => createDraft(() => row().note), {
    keyed: (row) => row.id,
  });
  rows()[1].set("half typed");
  flush();

  setList([
    { id: "a", note: "changed" },
    { id: "b", note: "two" },
  ]);
  flush();
  expect(rows()[0].value()).toBe("changed");
  expect(rows()[1].value()).toBe("half typed");
});

test("a form keeps only the fields typed in since the save began", () => {
  const sent = { name: "My Name", body: "one" };
  const now = { name: "My Name", body: "one two" };
  const saved = { name: "my-name", body: "one" };
  expect(fieldsAfterSave(now, sent, saved)).toEqual({
    name: "my-name",
    body: "one two",
  });
});
