import { afterAll, beforeAll, expect, test } from "bun:test";
import { flush } from "solid-js";
import { ALL_PROJECTS } from "~/lib/api/projectScope";

/* The real store after a reload with "All projects" saved, over a backend that stores p1. */

const real = { fetch: globalThis.fetch, localStorage: globalThis.localStorage };

const saved = new Map([["heph.projects.active", ALL_PROJECTS]]);
/** What the backend holds. Its listing leaves archived projects out, but not a selection
 *  that names one. */
const held = {
  activeId: "p1" as string | null,
  archived: new Map([
    ["p1", false],
    ["p2", false],
  ]),
};
const listing = () => ({
  projects: [...held.archived]
    .filter(([, archived]) => !archived)
    .map(([id]) => ({ id, name: id })),
  activeId: held.activeId,
});
let unlocked = false;
let refuse = false;
let refuseClear = false;
/** A backend that answers a cleared selection without clearing it. */
let stuck = false;
let asked: { path: string; scope: string | null }[] = [];

function projects(path: string, init?: RequestInit): unknown {
  const [, , id, act] = path.split("/");
  if (act === "activate") held.activeId = id!;
  else if (id === "deactivate" && !stuck) held.activeId = null;
  else if (init?.method === "PATCH") {
    const { archived } = JSON.parse(String(init.body)) as { archived: boolean };
    held.archived.set(id!, archived);
    return { id, name: id };
  }
  return listing();
}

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
        refuse || (refuseClear && path === "/projects/deactivate")
          ? Response.json({ detail: "The database is busy" }, { status: 500 })
          : Response.json(projects(path, init)),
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

/** Where the client, the saved header and the backend each say the scope is. */
const scopes = () => [
  store.activeProjectId(),
  saved.get("heph.projects.active") ?? null,
  held.activeId,
];

test("archiving the selected project clears it everywhere, and Undo brings it back", async () => {
  expect(scopes()).toEqual(["p1", "p1", "p1"]);
  const undo = await store.archiveProject("p1");
  await settle();
  expect(scopes()).toEqual([null, null, null]);
  await undo();
  await settle();
  expect(scopes()).toEqual(["p1", "p1", "p1"]);
});

test("Undo leaves a project picked since", async () => {
  const undo = await store.archiveProject("p1");
  await store.setActiveProject("p2");
  await undo();
  await settle();
  expect(scopes()).toEqual(["p2", "p2", "p2"]);
  expect(store.projectsListing()?.projects.map((p) => p.id)).toEqual([
    "p1",
    "p2",
  ]);
});

test("archiving another project leaves the selection alone", async () => {
  await store.archiveProject("p1");
  await settle();
  expect(scopes()).toEqual(["p2", "p2", "p2"]);
  held.archived.set("p1", false);
});

test("a selected project another window archived is cleared at the next read", async () => {
  held.archived.set("p2", true);
  store.refreshProjects();
  await settle();
  expect(scopes()).toEqual([null, null, null]);
  held.archived.set("p2", false);
});

test("a backend that keeps such a selection is asked to clear it once", async () => {
  await store.setActiveProject("p2");
  await settle();
  stuck = true;
  held.archived.set("p2", true);
  asked = [];
  store.refreshProjects();
  await settle();
  await settle();
  expect(
    asked.filter(({ path }) => path === "/projects/deactivate"),
  ).toHaveLength(1);
  expect(store.activeProjectId()).toBeNull();
  stuck = false;
  held.archived.set("p2", false);
});

test("a clearing that failed is asked again at the next read", async () => {
  await store.setActiveProject("p2");
  await settle();
  refuseClear = true;
  await store.archiveProject("p2");
  await settle();
  expect(scopes()).toEqual([null, null, "p2"]);

  refuseClear = false;
  store.refreshProjects();
  await settle();
  expect(scopes()).toEqual([null, null, null]);
  held.archived.set("p2", false);
});

test("a selected project another window deleted is cleared at the next read", async () => {
  await store.setActiveProject("p2");
  await settle();
  held.archived.delete("p2");
  held.activeId = null;
  store.refreshProjects();
  await settle();
  expect(scopes()).toEqual([null, null, null]);
  held.archived.set("p2", false);
});

test("showing a project widens the scope and takes nothing out of it", async () => {
  await store.showProject("p1");
  await settle();
  expect(scopes()).toEqual(["p1", "p1", "p1"]);

  await store.showProject("p2");
  await settle();
  expect(store.isUnscoped()).toBe(true);
  expect(saved.get("heph.projects.active")).toBe(ALL_PROJECTS);
  expect(held.activeId).toBe("p1");
});
