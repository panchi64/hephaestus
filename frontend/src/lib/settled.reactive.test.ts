import { expect, test } from "bun:test";
import { createMemo, createRoot, createSignal, flush } from "solid-js";
import { createSettled } from "./settled";

const tick = () => new Promise((r) => setTimeout(r, 5));

test("holds the last landed value while the next one loads, and reports a failure", async () => {
  const [n, setN] = createSignal(1);
  const settled = createRoot(() =>
    createSettled(
      createMemo(async () => {
        const v = n();
        await tick();
        if (v < 0) throw new Error("no");
        return v * 10;
      }),
    ),
  );
  flush();
  expect(settled.value()).toBeUndefined();
  await tick();
  await tick();
  flush();
  expect(settled.value()).toBe(10);

  setN(2);
  flush();
  expect(settled.value()).toBe(10);
  await tick();
  await tick();
  flush();
  expect(settled.value()).toBe(20);

  setN(-1);
  await tick();
  await tick();
  flush();
  expect(settled.failed()).toBe(true);
  expect(settled.error()).toMatchObject({ message: "no" });
  expect(settled.value()).toBe(20);

  setN(3);
  await tick();
  await tick();
  flush();
  expect(settled.failed()).toBe(false);
  expect(settled.error()).toBeUndefined();
});

test("hands back an API error as the plain object it is", async () => {
  const refusal = { status: 500, detail: "The database is busy" };
  const settled = createRoot(() =>
    createSettled(createMemo(() => Promise.reject(refusal))),
  );
  await tick();
  flush();
  expect(settled.error()).toEqual(refusal);
});

test("counts a repeated failure as a new landing", async () => {
  const [n, setN] = createSignal(-1);
  const settled = createRoot(() =>
    createSettled(
      createMemo(async () => {
        n();
        await tick();
        throw new Error("no");
      }),
    ),
  );
  await tick();
  await tick();
  flush();
  expect(settled.failed()).toBe(true);
  const first = settled.landed();

  setN(-2);
  await tick();
  await tick();
  flush();
  expect(settled.failed()).toBe(true);
  expect(settled.landed()).toBe(first + 1);
});
