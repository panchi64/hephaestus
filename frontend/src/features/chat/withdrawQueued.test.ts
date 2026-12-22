import { afterAll, expect, spyOn, test } from "bun:test";
import { flush } from "solid-js";
import { loadDraft, setDraftHome, toast, type ComposerAttachment } from "~/ui";
import { settle } from "~/ui/components/confirmState";
import type { InboxItem } from "./inbox";
import { provideComposer, returnDraft } from "./returnedDrafts";
import { noteQueued, withdrawQueued } from "./withdrawQueued";

const info = spyOn(toast, "info").mockReturnValue(0);
afterAll(() => info.mockRestore());

const FILE = { id: "up1", name: "a.png" } as ComposerAttachment;

const item = (id: string, over: Partial<InboxItem> = {}): InboxItem => ({
  id,
  text: `text ${id}`,
  source: "operator",
  sender: null,
  held: false,
  turn: false,
  notice: null,
  queuedAt: "",
  ...over,
});

function harness(
  queued: InboxItem,
  {
    taken = true,
    takesFiles = true,
  }: { taken?: boolean; takesFiles?: boolean } = {},
) {
  const asked: string[] = [];
  const back: [string, string[]][] = [];
  const done = withdrawQueued(queued.id, {
    items: [queued],
    withdraw: async (id) => {
      asked.push(id);
      return taken;
    },
    takesFiles,
    giveBack: (text, files) => back.push([text, files.map((f) => f.id)]),
  });
  return { asked, back, done };
}

test("the text and the files it was sent with come back", async () => {
  noteQueued("a", { files: [FILE], refs: ["src/a.ts"] });
  const h = harness(item("a", { turn: true }));
  await h.done;
  expect(h.back).toEqual([["text a", ["up1"]]]);
});

test("one that reached the model gives nothing back", async () => {
  const h = harness(item("b"), { taken: false });
  await h.done;
  expect(h.back).toEqual([]);
});

test("files this window doesn't know of are asked about first", async () => {
  const h = harness(item("c", { turn: true }));
  flush();
  expect(h.asked).toEqual([]);
  settle("cancel");
  await h.done;
  expect(h.asked).toEqual([]);
});

test.each([
  ["files", { files: [FILE], refs: [] }],
  ["references", { files: [], refs: ["src/a.ts"] }],
])("%s a composer can't take back are asked about first", async (_, sent) => {
  noteQueued("e", sent);
  const h = harness(item("e", { turn: true }), { takesFiles: false });
  flush();
  expect(h.asked).toEqual([]);
  settle("confirm");
  await h.done;
  expect(h.back).toEqual([["text e", []]]);
});

test("a plugin's message is not put in the operator's composer", async () => {
  const h = harness(item("d", { sender: "mail" }));
  await h.done;
  expect(h.asked).toEqual(["d"]);
  expect(h.back).toEqual([]);
});

test("text given back goes to its own composer, or to its draft once that has gone", () => {
  setDraftHome("agent:x", "memory");
  const room: string[] = [];
  const panel: string[] = [];
  const closeRoom = provideComposer({
    key: () => "chat:x",
    receive: (text) => room.push(text),
  });
  const closePanel = provideComposer({
    key: () => "agent:x",
    receive: (text) => panel.push(text),
  });
  returnDraft("agent:x", "while open");
  closePanel();
  returnDraft("agent:x", "after closing");
  closeRoom();
  expect(panel).toEqual(["while open"]);
  expect(room).toEqual([]);
  expect(loadDraft("agent:x")).toBe("after closing");
});
