import { expect, test } from "bun:test";
import { createRoot, createSignal, flush } from "solid-js";
import { watchWokenRuns } from "./historyLoad";

/** The watch over signals a test drives, counting the reads it asks for. */
function watched() {
  let reads = 0;
  const [thread, setThread] = createSignal<string | null>("c1");
  const [latest, setLatest] = createSignal<string | null | undefined>(
    undefined,
  );
  const [live, setLive] = createSignal<string | null>(null);
  const [idle, setIdle] = createSignal(true);
  const dispose = createRoot((end) => {
    watchWokenRuns({
      currentId: thread,
      latestRunId: latest,
      liveRunId: live,
      idle,
      catchUp: () => reads++,
    });
    return end;
  });
  flush();
  return {
    reads: () => reads,
    setThread,
    setLatest,
    setLive,
    setIdle,
    dispose,
  };
}

test("a run this room never streamed is read once, even one that has ended", () => {
  const w = watched();
  w.setLatest("r1");
  flush();
  expect(w.reads()).toBe(0);
  w.setLatest("r2");
  flush();
  expect(w.reads()).toBe(1);
  w.setLatest("r2");
  flush();
  expect(w.reads()).toBe(1);
  w.dispose();
});

test("the first run on a thread that had none is read", () => {
  const w = watched();
  w.setLatest(null);
  flush();
  expect(w.reads()).toBe(0);
  w.setLatest("r1");
  flush();
  expect(w.reads()).toBe(1);
  w.setLatest(null);
  flush();
  expect(w.reads()).toBe(1);
  w.dispose();
});

test("a run this room drove is not read again", () => {
  const w = watched();
  w.setLatest("r1");
  flush();
  w.setLive("r2");
  w.setIdle(false);
  flush();
  w.setLatest("r2");
  flush();
  w.setLive(null);
  w.setIdle(true);
  flush();
  expect(w.reads()).toBe(0);
  w.dispose();
});

test("one found while the room is busy is read once it is idle", () => {
  const w = watched();
  w.setLatest("r1");
  w.setIdle(false);
  flush();
  w.setLatest("r2");
  flush();
  expect(w.reads()).toBe(0);
  w.setIdle(true);
  flush();
  expect(w.reads()).toBe(1);
  w.dispose();
});

test("switching threads is not a woken run", () => {
  const w = watched();
  w.setLatest("r1");
  flush();
  w.setThread("c2");
  w.setLatest("r9");
  flush();
  expect(w.reads()).toBe(0);
  w.dispose();
});
