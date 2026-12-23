import { afterAll, beforeAll, expect, test } from "bun:test";
import { flush } from "solid-js";

/* The real catalog over a fake backend, for the by-id lookups' reactivity. */

const real = { fetch: globalThis.fetch, localStorage: globalThis.localStorage };

let endpoints = [{ id: "ep1", name: "First" }];

const settle = async (): Promise<void> => {
  for (let i = 0; i < 8; i++) {
    await new Promise((r) => setTimeout(r, 0));
    flush();
  }
};

let catalog: typeof import("./catalog");

beforeAll(async () => {
  Object.assign(globalThis, {
    localStorage: {
      getItem: () => "token",
      setItem: () => {},
      removeItem: () => {},
    },
    fetch: (url: string) => {
      const path = new URL(String(url)).pathname;
      if (path === "/auth/status")
        return Promise.resolve(
          Response.json({
            initialized: true,
            unlocked: true,
            auth_enabled: false,
            db_missing: false,
            workspace: "open",
            workspace_failure: null,
          }),
        );
      if (path === "/models/endpoints")
        return Promise.resolve(Response.json(endpoints));
      // Read as the session unlocks, when another test file has loaded the projects store.
      if (path === "/projects")
        return Promise.resolve(Response.json({ projects: [], activeId: null }));
      return Promise.resolve(
        Response.json([{ id: "anthropic", display_name: "Anthropic" }]),
      );
    },
  });
  const session = await import("~/lib/stores/session");
  // A fresh instance: another test file may hold one that read an earlier backend.
  const isolated: string = "./catalog?by-id";
  catalog = (await import(isolated)) as typeof import("./catalog");
  await session.useSession().refresh();
  await settle();
});

afterAll(() => {
  Object.assign(globalThis, real);
});

test("finds an endpoint and a provider by id", () => {
  expect(catalog.endpointById("ep1")?.name).toBe("First");
  expect(catalog.providerById("anthropic")?.displayName).toBe("Anthropic");
});

test("an unknown or absent id finds nothing", () => {
  expect(catalog.endpointById("gone")).toBeUndefined();
  expect(catalog.endpointById(null)).toBeUndefined();
  expect(catalog.providerById(undefined)).toBeUndefined();
});

test("follows a catalog re-read", async () => {
  endpoints = [{ id: "ep2", name: "Second" }];
  catalog.refreshEndpoints();
  await settle();
  expect(catalog.endpointById("ep1")).toBeUndefined();
  expect(catalog.endpointById("ep2")?.name).toBe("Second");
});
