import { afterAll, expect, spyOn, test } from "bun:test";
import { flush } from "solid-js";
import { toast, type ComposerAttachment } from "~/ui";
import { settle } from "~/ui/components/confirmState";
import type { InboxItem } from "./inbox";
import { noteQueued, withdrawQueued } from "./withdrawQueued";

const info = spyOn(toast, "info").mockReturnValue(0);
afterAll(() => info.mockRestore());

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

function harness(queued: InboxItem, taken = true) {
  const asked: string[] = [];
  const back: [string, string[]][] = [];
  const done = withdrawQueued(queued.id, {
    items: [queued],
    withdraw: async (id) => {
      asked.push(id);
      return taken ? queued : null;
    },
    giveBack: (text, files) => back.push([text, files.map((f) => f.id)]),
  });
  return { asked, back, done };
}

test("the text and the files it was sent with come back", async () => {
  noteQueued("a", [{ id: "up1", name: "a.png" } as ComposerAttachment]);
  const h = harness(item("a", { turn: true }));
  await h.done;
  expect(h.back).toEqual([["text a", ["up1"]]]);
});

test("one that reached the model gives nothing back", async () => {
  const h = harness(item("b"), false);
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

test("a plugin's message is not put in the operator's composer", async () => {
  const h = harness(item("d", { sender: "mail" }));
  await h.done;
  expect(h.asked).toEqual(["d"]);
  expect(h.back).toEqual([]);
});
