import { afterEach, expect, test } from "bun:test";
import { createRoot, flush } from "solid-js";
import { API_BASE } from "~/lib/config";
import { createCompareController } from "./data";

const realFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = realFetch;
});

test("leaving while a first send is still being accepted deletes the threads it makes", async () => {
  const accept: (() => void)[] = [];
  const deleted: string[] = [];
  globalThis.fetch = Object.assign(
    (input: string | URL | Request, init?: RequestInit): Promise<Response> => {
      const path = String(input).slice(API_BASE.length);
      if (init?.method === "DELETE") deleted.push(path);
      if (init?.method !== "POST" || path !== "/chat")
        return Promise.resolve(Response.json([]));
      const id = `c${accept.length}`;
      return new Promise((resolve) => {
        accept.push(() =>
          resolve(Response.json({ conversation_id: id, run_id: `r-${id}` })),
        );
      });
    },
    { preconnect: realFetch.preconnect },
  );

  const { compare, dispose } = createRoot((end) => ({
    compare: createCompareController(),
    dispose: end,
  }));
  flush();
  compare.send("Which is faster?");
  await Bun.sleep(5);
  dispose();
  await Bun.sleep(5);
  expect(accept).toHaveLength(2);
  expect(deleted).toEqual([]);

  for (const answer of accept) answer();
  await Bun.sleep(5);
  expect(deleted.toSorted()).toEqual([
    "/conversations/c0",
    "/conversations/c1",
  ]);
});
