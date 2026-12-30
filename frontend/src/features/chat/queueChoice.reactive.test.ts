import { expect, test } from "bun:test";
import { createRoot, createSignal, flush } from "solid-js";
import { createQueueChoice } from "./queueChoice";

function waiting(granted = true) {
  const [canPause, setCanPause] = createSignal(true);
  const { state, dispose } = createRoot((end) => ({
    state: createQueueChoice(canPause, async () => granted),
    dispose: end,
  }));
  flush();
  return {
    state,
    dispose,
    offer: (can: boolean) => {
      setCanPause(can);
      flush();
    },
  };
}

test("a pause stands while it is being made, and opens again if more is in the way", async () => {
  const w = waiting();
  await w.state.pause();
  flush();
  expect(w.state.choice()).toBe("pausing");
  w.offer(false);
  expect(w.state.choice()).toBe("pausing");
  w.offer(true);
  expect(w.state.choice()).toBe("open");
  w.dispose();
});

test("a pause that couldn't be had leaves the choice open", async () => {
  const w = waiting(false);
  await w.state.pause();
  flush();
  expect(w.state.choice()).toBe("open");
  w.dispose();
});

test("keep waiting stays chosen for the whole wait", () => {
  const w = waiting();
  w.state.keepWaiting();
  w.offer(false);
  w.offer(true);
  expect(w.state.choice()).toBe("waiting");
  w.dispose();
});
