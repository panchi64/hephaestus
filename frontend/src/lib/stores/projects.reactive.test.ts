import { afterAll, beforeAll, expect, test } from "bun:test";
import { flush } from "solid-js";
import { ALL_PROJECTS } from "~/lib/api/projectScope";

/* The real store after a reload with "All projects" saved, over a backend that stores p1. */

const real = { fetch: globalThis.fetch, localStorage: globalThis.localStorage };

const saved = new Map([["heph.projects.active", ALL_PROJECTS]]);
const listing = { projects: [], activeId: "p1" };
let unlocked = false;
let refuse = false;
let asked: { path: string; scope: string | null }[] = [];

const settle = async (): Promise<void> => {
  for (let i = 0; i < 8; i++) {
    await new Promise((r) => setTimeout(r, 0));
    flush();
  }
};

let store: typeof import("./projects");
let session: typeof import("./session");

beforeAll(async () => {
  Object.assign(globalThis, {
    localStorage: {
      getItem: (key: string) => saved.get(key) ?? null,
      setItem: (key: string, value: string) => void saved.set(key, value),
      removeItem: (key: string) => void saved.delete(key),
    },
    fetch: (url: string, init?: RequestInit) => {
      const path = new URL(String(url)).pathname;
      asked.push({
        path,
        scope: new Headers(init?.headers).get("X-Heph-Project"),
      });
      if (path === "/auth/status")
        return Promise.resolve(
          Response.json({
            initialized: true,
            unlocked,
            auth_enabled: false,
            db_missing: false,
            workspace: unlocked ? "open" : "locked",
            workspace_failure: null,
          }),
        );
      return Promise.resolve(
        refuse
          ? Response.json({ detail: "The database is busy" }, { status: 500 })
          : Response.json(listing),
      );
    },
  });
  store = await import("./projects");
  session = await import("./session");
  await settle();
});

afterAll(() => {
  Object.assign(globalThis, real);
});

test("a locked start asks for no projects and keeps the saved scope", () => {
  expect(asked.map(({ path }) => path)).not.toContain("/projects");
  expect(saved.get("heph.projects.active")).toBe(ALL_PROJECTS);
  expect(store.isUnscoped()).toBe(true);
});

test("unlocking reads every project, still under All projects", async () => {
  unlocked = true;
  await session.refresh();
  await settle();
  expect(asked).toContainEqual({ path: "/projects", scope: ALL_PROJECTS });
  expect(store.isUnscoped()).toBe(true);
  expect(store.activeProjectId()).toBeNull();
  expect(saved.get("heph.projects.active")).toBe(ALL_PROJECTS);
});

test("a refused read gives its reason, and a refused switch the stored project", async () => {
  refuse = true;
  store.refreshProjects();
  await settle();
  expect(store.projectsError()).toMatchObject({
    detail: "The database is busy",
  });

  const switched = store.setActiveProject("p2").catch((err: unknown) => err);
  await settle();
  expect(await switched).toMatchObject({ detail: "The database is busy" });
  expect(store.activeProjectId()).toBe("p1");
  refuse = false;
  store.setUnscoped(true);
  await settle();
});

test("leaving All projects lands on the backend's stored project", async () => {
  store.setUnscoped(false);
  await settle();
  expect(store.activeProjectId()).toBe("p1");
  asked = [];
  store.refreshProjects();
  await settle();
  expect(asked).toEqual([{ path: "/projects", scope: "p1" }]);
});
