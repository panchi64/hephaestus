import { expect, test } from "bun:test";
import { createRoot, createSignal, flush } from "solid-js";
import { createFormSave } from "./createFormSave";

/** A dialog that stays mounted, is open on `target`, and closes once saved. */
function dialog() {
  const [target, setTarget] = createSignal<string | null>(null);
  const answers: (() => void)[] = [];
  const saves = createRoot(() => createFormSave(target));
  const save = async (): Promise<void> => {
    const sent = saves.start();
    if (!sent) return;
    try {
      await new Promise<void>((resolve) => answers.push(resolve));
      if (sent.here()) setTarget(null);
    } finally {
      sent.done();
    }
  };
  return {
    saves,
    target,
    open: (id: string | null): void => {
      setTarget(id);
      flush();
    },
    sent: () => answers.length,
    save: () => {
      const done = save();
      flush();
      return done;
    },
    answer: (nth: number) => answers[nth]?.(),
  };
}

test("a save closes the form that sent it", async () => {
  const d = dialog();
  d.open("a");
  const done = d.save();
  expect(d.saves.saving()).toBe(true);
  d.answer(0);
  await done;
  flush();
  expect(d.target()).toBeNull();
  expect(d.saves.saving()).toBe(false);
});

test("a form opened again is free to save, and the first answer leaves it open", async () => {
  const d = dialog();
  d.open("a");
  const first = d.save();
  d.open(null);
  d.open("a");
  expect(d.saves.saving()).toBe(false);
  const second = d.save();
  expect(d.sent()).toBe(2);

  d.answer(0);
  await first;
  flush();
  expect(d.target()).toBe("a");
  expect(d.saves.saving()).toBe(true);

  d.answer(1);
  await second;
  flush();
  expect(d.target()).toBeNull();
});

test("one opening sends one save at a time", async () => {
  const d = dialog();
  d.open("a");
  const done = d.save();
  await d.save();
  expect(d.sent()).toBe(1);
  d.answer(0);
  await done;
});

test("a form that has gone is not the one on screen", () => {
  const { saves, leave } = createRoot((end) => ({
    saves: createFormSave(),
    leave: end,
  }));
  flush();
  const sent = saves.start();
  expect(sent?.here()).toBe(true);
  leave();
  expect(sent?.here()).toBe(false);
});
