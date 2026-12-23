import { describe, expect, it } from "bun:test";
import { createRoot, flush } from "solid-js";
import {
  createLibraryEdits,
  type LibraryEditSource,
} from "./createLibraryEdits";

/** An editor on two files whose first write waits to be released. */
function editor(saveExtra?: LibraryEditSource["saveExtra"]) {
  const written: [string, string][] = [];
  const held = Promise.withResolvers<void>();
  const { edit, dispose } = createRoot((dispose) => ({
    edit: createLibraryEdits({
      files: [{ path: "SKILL.md" }, { path: "notes.md" }],
      saveFile: async (path, text) => {
        await held.promise;
        written.push([path, text]);
      },
      saveExtra,
    }),
    dispose,
  }));
  const type = (path: string, text: string) => {
    edit.onDraft(path, text);
    flush();
  };
  edit.start();
  edit.onLoaded("SKILL.md", "old");
  edit.onLoaded("notes.md", "old");
  flush();
  return { edit, type, written, release: held.resolve, dispose };
}

it("adding a file never replaces one that is there", async () => {
  const added: string[] = [];
  const { edit, dispose } = createRoot((dispose) => ({
    edit: createLibraryEdits({
      files: [{ path: "SKILL.md" }, { path: "references/notes.md" }],
      onAddFile: async (path) => void added.push(path),
    }),
    dispose,
  }));
  expect(await edit.addFile("references/notes.md")).toBe(false);
  flush();
  expect(edit.error()).toContain("already a file");
  expect(await edit.addFile("references/more.md")).toBe(true);
  expect(added).toEqual(["references/more.md"]);
  dispose();
});

describe("createLibraryEdits save", () => {
  it("closes on what it wrote", async () => {
    const { edit, type, release, dispose } = editor();
    type("SKILL.md", "new");
    const saving = edit.save();
    release();
    expect(await saving).toBe(true);
    flush();
    expect([edit.editing(), edit.dirty()]).toEqual([false, false]);
    dispose();
  });

  it("stays open on text typed while it ran", async () => {
    const { edit, type, written, release, dispose } = editor();
    type("SKILL.md", "first");
    const saving = edit.save();
    type("SKILL.md", "first and more");
    type("notes.md", "new note");
    release();
    expect(await saving).toBe(false);
    flush();
    expect(written).toEqual([["SKILL.md", "first"]]);
    expect([edit.editing(), edit.dirty()]).toEqual([true, true]);
    expect({ ...edit.drafts }).toEqual({
      "SKILL.md": "first and more",
      "notes.md": "new note",
    });
    dispose();
  });

  it("stays open when the unsaved model changed again", async () => {
    const { edit, type, release, dispose } = editor(async () => false);
    type("SKILL.md", "new");
    const saving = edit.save();
    release();
    expect(await saving).toBe(false);
    flush();
    expect(edit.editing()).toBe(true);
    dispose();
  });
});
