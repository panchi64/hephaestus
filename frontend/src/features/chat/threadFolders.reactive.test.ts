import { afterEach, beforeEach, expect, test } from "bun:test";
import { createRoot, createSignal, flush } from "solid-js";
import type { StagedFolder } from "~/lib/stores/stagedFolders";
import { toastMessages } from "~/ui/components/Toast";
import { createThreadFolders } from "./threadFolders";

const realFetch = globalThis.fetch;
let asked: { method: string; path: string; body: unknown }[] = [];
let held: {
  projectId: string;
  path: string;
  name: string;
  writable: boolean;
}[];
let refuse: string | null = null;
let ends: (() => void)[] = [];

const nameOf = (path: string): string => path.split("/").at(-1) ?? path;

beforeEach(() => {
  asked = [];
  held = [];
  refuse = null;
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input instanceof Request ? input.url : input));
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    asked.push({ method, path: url.pathname + url.search, body });
    if (refuse && method === "POST")
      return Response.json({ detail: refuse }, { status: 422 });
    if (url.pathname === "/operator/folders/check")
      return Response.json({
        path: body.path,
        name: nameOf(body.path),
        covered: body.beside.some((f: StagedFolder) => f.path === body.path),
      });
    if (method === "POST")
      held.push({
        projectId: `p${held.length + 1}`,
        path: body.path,
        name: nameOf(body.path),
        writable: true,
      });
    if (method === "PATCH") held[0]!.writable = body.writable;
    if (method === "DELETE") held = [];
    return Response.json({ folders: held, changed: true });
  }) as typeof fetch;
});

afterEach(() => {
  for (const end of ends) end();
  ends = [];
  globalThis.fetch = realFetch;
});

const settle = async (): Promise<void> => {
  for (let i = 0; i < 20; i++) {
    await new Promise((resolve) => setTimeout(resolve, 0));
    flush();
  }
};

function composer(options: {
  id?: string | null;
  notice?: boolean;
  /** What the folder window answers; left out where none can open. */
  pick?: () => Promise<string | null>;
  typed?: (string | null)[];
  working?: boolean;
}) {
  const [staged, setStaged] = createSignal<readonly StagedFolder[]>([]);
  const typed = [...(options.typed ?? [])];
  const offered: (string | undefined)[] = [];
  const closed: true[] = [];
  const [at, open] = createSignal({ id: options.id ?? null, visit: "v1" });
  const folders = createRoot((end) => {
    ends.push(end);
    return createThreadFolders({
      conversationId: () => at().id,
      visit: () => at().visit,
      staged,
      setStaged,
      working: () => options.working ?? false,
      asks: {
        choose:
          options.pick ?? (() => Promise.reject(new Error("No folder window"))),
        close: () => closed.push(true),
        notice: async () => options.notice ?? true,
        path: async (from) => {
          offered.push(from);
          return typed.shift() ?? null;
        },
      },
    });
  });
  flush();
  return { folders, staged, offered, closed, open };
}

const chooses = (path: string | null) => async () => path;

test("a folder chosen for a new thread is staged, and changed without a request", async () => {
  const { folders, staged } = composer({ pick: chooses("/p/photos") });
  folders.add();
  await settle();
  expect(staged()).toEqual([
    { path: "/p/photos", name: "photos", writable: true },
  ]);
  const before = asked.length;
  folders.setWritable(folders.items()[0]!, false);
  flush();
  expect(staged()[0]!.writable).toBe(false);
  folders.remove(folders.items()[0]!);
  flush();
  expect(folders.items()).toEqual([]);
  expect(asked.length).toBe(before);
});

test("backing out of the notice or the chooser adds nothing", async () => {
  const refused = composer({ notice: false, pick: chooses("/p/photos") });
  refused.folders.add();
  const cancelled = composer({ pick: chooses(null) });
  cancelled.folders.add();
  await settle();
  expect(refused.staged()).toEqual([]);
  expect(cancelled.staged()).toEqual([]);
  expect(cancelled.folders.choosing()).toBe(false);
});

test("a path is typed only on request, and a refused one is offered again", async () => {
  refuse = "/etc belongs to the system, so it can't be added.";
  const { folders, offered } = composer({ typed: ["/etc", null] });
  folders.add();
  await settle();
  expect(offered).toEqual([]);
  expect(folders.choosing()).toBe(false);
  expect(toastMessages().join()).toContain("Couldn't open the folder window");
  folders.typeInstead();
  await settle();
  expect(offered).toEqual(["", "/etc"]);
});

test("a folder goes to the thread it was asked for, whatever is open by then", async () => {
  let answer = (_: string | null): void => {};
  const pick = () =>
    new Promise<string | null>((resolve) => (answer = resolve));
  const { folders, open } = composer({ id: "t1", pick });
  await settle();
  folders.add();
  await settle();
  open({ id: "t2", visit: "v1" });
  await settle();
  answer("/p/taxes");
  await settle();
  const posts = asked.filter((a) => a.method === "POST").map((a) => a.path);
  expect(posts).toEqual(["/operator/conversations/t1/folders"]);
});

test("one asked for a new thread since left is not given to the next", async () => {
  let answer = (_: string | null): void => {};
  const pick = () =>
    new Promise<string | null>((resolve) => (answer = resolve));
  const { folders, staged, open } = composer({ pick });
  folders.add();
  await settle();
  open({ id: null, visit: "v2" });
  answer("/p/taxes");
  await settle();
  expect(staged()).toEqual([]);
});

test("a folder is checked beside those already staged", async () => {
  const { folders, staged } = composer({ pick: chooses("/p/photos") });
  folders.add();
  await settle();
  folders.add();
  await settle();
  expect(staged()).toHaveLength(1);
  expect(asked.at(-1)!.body).toEqual({
    path: "/p/photos",
    beside: [{ path: "/p/photos", writable: true }],
  });
});

test("the button works again once the window was given up on", async () => {
  let opened = 0;
  const { folders, closed } = composer({
    pick: () => {
      opened += 1;
      return new Promise(() => {});
    },
    typed: ["/p/typed"],
  });
  folders.add();
  await settle();
  folders.typeInstead();
  await settle();
  expect(closed).toHaveLength(1);
  folders.add();
  await settle();
  expect(opened).toBe(2);
});

test("typing instead of choosing ignores what the open chooser answers later", async () => {
  let answer = (_: string | null): void => {};
  const { folders, staged } = composer({
    pick: () => new Promise((resolve) => (answer = resolve)),
    typed: ["/p/typed"],
  });
  folders.add();
  await settle();
  expect(folders.choosing()).toBe(true);
  folders.typeInstead();
  await settle();
  answer("/p/late");
  await settle();
  expect(staged().map((f) => f.path)).toEqual(["/p/typed"]);
  expect(folders.choosing()).toBe(false);
});

test("an existing thread's folder is added and lowered at rest without a stop", async () => {
  const { folders } = composer({ id: "t1", pick: chooses("/p/photos") });
  await settle();
  folders.add();
  await settle();
  expect(folders.items().map((f) => f.name)).toEqual(["photos"]);
  folders.setWritable(folders.items()[0]!, false);
  await settle();
  expect(folders.items()[0]!.writable).toBe(false);
  expect(asked.at(-1)).toMatchObject({
    method: "PATCH",
    path: "/operator/conversations/t1/folders/p1",
  });
});

test("taking access away while Talos works stops it, and giving it doesn't", async () => {
  held = [{ projectId: "p1", path: "/p/a", name: "a", writable: false }];
  const { folders } = composer({ id: "t1", working: true });
  await settle();
  folders.setWritable(folders.items()[0]!, true);
  await settle();
  expect(asked.at(-1)!.path).not.toContain("stop");
  folders.remove(folders.items()[0]!);
  await settle();
  expect(asked.at(-1)!.path).toBe(
    "/operator/conversations/t1/folders/p1?stop=true",
  );
  expect(folders.items()).toEqual([]);
});
