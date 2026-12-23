import { expect, test } from "bun:test";
import { createRoot, flush } from "solid-js";
import { createQueuedEdit } from "./queuedEdit";

function editor() {
  const log: string[] = [];
  let thread = "a";
  const { edit, leave } = createRoot((end) => ({
    edit: createQueuedEdit({
      messageId: () => "q1",
      queued: () => true,
      initial: () => "as sent",
      onSave: (text) => log.push(`save:${text}`),
      onHold: (held) => log.push(`hold:${held}`),
      returnTo: () => {
        const opened = thread;
        return (text) => log.push(`${opened}:${text}`);
      },
    }),
    leave: end,
  }));
  edit.start();
  flush();
  return {
    edit,
    log,
    /** The thread changes, and the row goes with it. */
    leave: async () => {
      thread = "b";
      leave();
      await Promise.resolve();
    },
  };
}

test("an edit taken off screen gives its text back to the thread it was opened in", async () => {
  const r = editor();
  r.edit.write("rewritten");
  flush();
  expect(r.edit.changed()).toBe(true);
  await r.leave();
  expect(r.log).toEqual(["hold:true", "hold:false", "a:rewritten"]);
});

test("one with nothing changed, saved or given up gives nothing back", async () => {
  const untouched = editor();
  await untouched.leave();
  expect(untouched.log).toEqual(["hold:true", "hold:false"]);

  const saved = editor();
  saved.edit.write("rewritten");
  saved.edit.save();
  await saved.leave();
  expect(saved.log).toEqual(["hold:true", "save:rewritten", "hold:false"]);

  const dropped = editor();
  dropped.edit.write("rewritten");
  dropped.edit.cancel();
  await dropped.leave();
  expect(dropped.log).toEqual(["hold:true", "hold:false"]);
});
