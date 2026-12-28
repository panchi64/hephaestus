import { expect, test } from "bun:test";
import { takeSignInReturn } from "./signInReturn";

/** Runs a return and lists what happened, in order. */
async function land(search: string, fail = false): Promise<string[]> {
  const seen: string[] = [];
  await takeSignInReturn(search, {
    clear: () => seen.push("clear"),
    finish: (state, code) => {
      seen.push(`finish ${state} ${code}`);
      return fail
        ? Promise.reject(new Error("expired"))
        : Promise.resolve("a1");
    },
    connected: (id) => seen.push(`connected ${id}`),
    refused: (error) => seen.push(`refused ${error}`),
    failed: () => seen.push("failed"),
  });
  return seen;
}

test("a granted sign-in leaves the address before it is finished, once", async () => {
  expect(await land("?state=s&code=c&scope=x&authuser=0")).toEqual([
    "clear",
    "finish s c",
    "connected a1",
  ]);
});

test("a declined one is cleared and never sent", async () => {
  expect(await land("?error=access_denied&state=s")).toEqual([
    "clear",
    "refused access_denied",
  ]);
});

test("a failure is reported", async () => {
  expect(await land("?state=s&code=c", true)).toEqual([
    "clear",
    "finish s c",
    "failed",
  ]);
});

test("a page opened normally does nothing", async () => {
  expect(await land("")).toEqual([]);
  expect(await land("?settings=models")).toEqual([]);
  expect(await land("?code=c")).toEqual([]);
});
