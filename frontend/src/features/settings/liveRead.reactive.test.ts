import { expect, test } from "bun:test";
import { flush } from "solid-js";
import { liveRead } from "./liveRead";

test("a failed first read says why, and a later one clears it", async () => {
  let fail = true;
  const read = liveRead(async () => {
    if (fail) throw { detail: "no" };
    return 1;
  });

  await read.refresh();
  flush();
  expect(read.value()).toBeNull();
  expect(read.failure()).toEqual({ error: { detail: "no" } });

  fail = false;
  await read.refresh();
  flush();
  expect(read.value()).toBe(1);
  expect(read.failure()).toBeNull();

  fail = true;
  await read.refresh();
  flush();
  expect(read.value()).toBe(1);
});
