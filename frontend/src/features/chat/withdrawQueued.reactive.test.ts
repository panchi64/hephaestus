import { afterAll, afterEach, beforeEach, expect, spyOn, test } from "bun:test";
import { createRoot, createSignal, flush, mapArray } from "solid-js";
import { loadDraft, toast, type ComposerAttachment } from "~/ui";
import type { InboxItem } from "./inbox";
import { createQueuedEdit, type QueuedEdit } from "./queuedEdit";
import { returnDraft } from "./returnedDrafts";
import { createReturningRecall } from "./returningRecall";
import { noteQueued, withdrawQueued } from "./withdrawQueued";

/* Editors over a real inbox signal: a row goes, and its editor with it, when the withdrawal
   takes the message out. */

const real = globalThis.localStorage;
const info = spyOn(toast, "info").mockReturnValue(0);
const FILE = { id: "up1", name: "a.png" } as ComposerAttachment;
const KEY = "chat:a";
const QUEUED = {
  id: "q1",
  text: "as sent",
  source: "operator",
  sender: null,
} as InboxItem;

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

let end = (): void => {};
afterEach(() => end());
afterAll(() => {
  Object.assign(globalThis, { localStorage: real });
  info.mockRestore();
});

const tick = async (): Promise<void> => {
  await new Promise((r) => setTimeout(r, 0));
  flush();
};

function room() {
  const [items, setItems] = createSignal<InboxItem[]>([QUEUED]);
  const saved: string[] = [];
  const held: boolean[] = [];
  const editor = (item: () => InboxItem): QueuedEdit =>
    createQueuedEdit({
      messageId: () => item().id,
      queued: () => true,
      initial: () => item().text,
      onHold: (on) => held.push(on),
      onSave: (text) => saved.push(text),
      returnTo: () => (text) => returnDraft(KEY, text),
    });
  const view = createRoot((dispose) => {
    end = dispose;
    return {
      bubble: mapArray(items, editor, { keyed: (i) => i.id }),
      dock: mapArray(items, editor, { keyed: (i) => i.id }),
      recall: createReturningRecall({
        draftKey: () => KEY,
        items,
        editQueued: (_, text) => saved.push(text),
        holdQueued: () => {},
      }),
    };
  });
  flush();
  let reply = (_: boolean): void => {};
  const done = { withdrawn: Promise.resolve() };
  return {
    bubble: view.bubble()[0]!,
    dock: view.dock()[0]!,
    recall: view.recall,
    saved,
    held,
    /** Presses Withdraw; the request stays out until `answer`. */
    withdraw: () => {
      done.withdrawn = withdrawQueued("q1", {
        items: items(),
        withdraw: async () => {
          const ok = await new Promise<boolean>((r) => (reply = r));
          if (ok) setItems([]);
          return ok;
        },
        takesFiles: true,
        giveBack: (text, files) => returnDraft(KEY, text, files),
      });
      flush();
    },
    /** The run says so before the request is answered. */
    rowGoes: () => {
      setItems([]);
      flush();
    },
    answer: async (ok = true) => {
      reply(ok);
      await done.withdrawn;
      await tick();
    },
  };
}

const type = (edit: QueuedEdit, text: string): void => {
  edit.start();
  flush();
  edit.write(text);
  flush();
};

for (const eventFirst of [false, true])
  test(`a message edited while it is withdrawn comes back once, as typed${eventFirst ? ", with the run's event first" : ""}`, async () => {
    const r = room();
    r.withdraw();
    type(r.bubble, "rewritten");
    if (eventFirst) r.rowGoes();
    await r.answer();
    expect(loadDraft(KEY)).toBe("rewritten");
    expect(r.held).toEqual([]);
  });

test("one open in the thread and withdrawn from the dock comes back once", async () => {
  const r = room();
  type(r.bubble, "rewritten");
  r.withdraw();
  await r.answer();
  expect(loadDraft(KEY)).toBe("rewritten");
});

test("so does one open in the composer", async () => {
  const r = room();
  r.recall.api.step("older");
  flush();
  r.recall.api.write("rewritten");
  flush();
  r.withdraw();
  await r.answer();
  expect(loadDraft(KEY)).toBe("rewritten");
});

test("an editor open with nothing changed gives the message back as it was sent", async () => {
  const r = room();
  r.bubble.start();
  flush();
  r.withdraw();
  await r.answer();
  expect(loadDraft(KEY)).toBe("as sent");
});

test("an edit saved while the message is withdrawn is not sent to it, and comes back", async () => {
  const r = room();
  r.withdraw();
  type(r.dock, "rewritten");
  r.dock.save();
  await r.answer();
  expect(r.saved).toEqual([]);
  expect(loadDraft(KEY)).toBe("rewritten");
});

test("a withdrawal that failed loses nothing typed", async () => {
  const r = room();
  r.withdraw();
  type(r.dock, "rewritten");
  r.dock.save();
  await r.answer(false);
  expect(loadDraft(KEY)).toBe("rewritten");
});

test("the files the message left with come back beside what was typed", async () => {
  noteQueued("q1", { files: [FILE], refs: [] });
  const back: string[][] = [];
  const [items, setItems] = createSignal<InboxItem[]>([QUEUED]);
  const edits = createRoot((dispose) => {
    end = dispose;
    return mapArray(
      items,
      (item) =>
        createQueuedEdit({
          messageId: () => item().id,
          queued: () => true,
          initial: () => item().text,
          onSave: () => {},
          returnTo: () => (text) => back.push([text]),
        }),
      { keyed: (i) => i.id },
    );
  });
  flush();
  type(edits()[0]!, "rewritten");
  await withdrawQueued("q1", {
    items: items(),
    withdraw: async () => {
      setItems([]);
      return true;
    },
    takesFiles: true,
    giveBack: (text, files) => back.push([text, ...files.map((f) => f.id)]),
  });
  await tick();
  expect(back).toEqual([["rewritten", "up1"]]);
});
