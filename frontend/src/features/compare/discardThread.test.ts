import { afterEach, expect, test } from "bun:test";
import { API_BASE } from "~/lib/config";
import { discardThread } from "./discardThread";

const realFetch = globalThis.fetch;

afterEach(() => {
  globalThis.fetch = realFetch;
});

/** A thread run `r1` holds, whose first `refusals` deletes answer `status`. */
function heldThread(refusals: number, status = 409): string[] {
  const calls: string[] = [];
  let left = refusals;
  globalThis.fetch = Object.assign(
    (input: string | URL | Request, init?: RequestInit): Promise<Response> => {
      const method = init?.method ?? "GET";
      if (method === "GET")
        return Promise.resolve(Response.json({ active_run: { id: "r1" } }));
      calls.push(`${method} ${String(input).slice(API_BASE.length)}`);
      return Promise.resolve(
        method === "DELETE" && left-- > 0
          ? Response.json({ detail: "no" }, { status })
          : Response.json({}),
      );
    },
    { preconnect: realFetch.preconnect },
  );
  return calls;
}

test("an idle thread is deleted at once", async () => {
  const calls = heldThread(0);
  await discardThread("c1", 0);
  expect(calls).toEqual(["DELETE /conversations/c1"]);
});

test("a thread its run still holds is deleted once the run is stopped", async () => {
  const calls = heldThread(1);
  await discardThread("c1", 0);
  expect(calls).toEqual([
    "DELETE /conversations/c1",
    "POST /runs/r1/cancel",
    "DELETE /conversations/c1",
  ]);
});

test("any other refusal is final", async () => {
  const calls = heldThread(1, 404);
  await discardThread("c1", 0);
  expect(calls).toHaveLength(1);
});

test("a run that never lets go is given up on", async () => {
  const calls = heldThread(Infinity);
  await discardThread("c1", 0);
  expect(calls.filter((c) => c.startsWith("DELETE"))).toHaveLength(20);
});
