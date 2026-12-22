import { describe, expect, it } from "bun:test";
import { createMemo, createRoot, createStore, flush } from "solid-js";
import { hasDraftChanges, type WorkflowDraft } from "./model";

const stored: WorkflowDraft = {
  name: "standup",
  title: "Standup",
  description: "",
  argumentHint: "",
  body: "Summarise.",
};

describe("hasDraftChanges", () => {
  it("follows a store draft from inside a memo, as the unsaved guard reads it", () => {
    const { setDraft, dirty, dispose } = createRoot((dispose) => {
      const [draft, setDraft] = createStore<WorkflowDraft>({ ...stored });
      const dirty = createMemo(() => hasDraftChanges(draft, stored));
      return { setDraft, dirty, dispose };
    });
    expect(dirty()).toBe(false);
    setDraft((d) => {
      d.body = "Summarise yesterday.";
    });
    flush();
    expect(dirty()).toBe(true);
    setDraft((d) => {
      d.body = stored.body;
    });
    flush();
    expect(dirty()).toBe(false);
    dispose();
  });
});
