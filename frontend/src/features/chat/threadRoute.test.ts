import { describe, expect, test } from "bun:test";
import {
  placeOf,
  redirectFor,
  resolveThread,
  seatFor,
  threadPath,
  viewTitle,
  type ThreadSituation,
  type ThreadView,
} from "./threadRoute";

const at = (
  pathname: string,
  rest: Partial<ThreadSituation> = {},
): ThreadSituation => ({
  place: placeOf(pathname),
  sessions: [{ id: "newest" }, { id: "older" }],
  sessionsFailed: false,
  adopted: null,
  privateId: null,
  privateLocked: false,
  stagedShut: false,
  seat: null,
  history: "idle",
  ...rest,
});

const views = (pathname: string, rest?: Partial<ThreadSituation>): ThreadView =>
  resolveThread(at(pathname, rest));

describe("placeOf", () => {
  test("reads the three kinds of chat URL, and nothing else", () => {
    expect(placeOf("/chat")).toEqual({ at: "entry" });
    expect(placeOf("/chat/")).toEqual({ at: "entry" });
    expect(placeOf("/chat/new")).toEqual({ at: "new" });
    expect(placeOf("/chat/c1")).toEqual({ at: "thread", id: "c1" });
    expect(placeOf("/chat/c1/x")).toEqual({ at: "elsewhere" });
    expect(placeOf("/chatter")).toEqual({ at: "elsewhere" });
    expect(placeOf("/")).toEqual({ at: "elsewhere" });
  });

  test("an id survives the trip through its path", () => {
    expect(placeOf(threadPath("a/b é"))).toEqual({ at: "thread", id: "a/b é" });
    expect(placeOf("/chat/%E0%A4%A")).toEqual({
      at: "thread",
      id: "%E0%A4%A",
    });
  });
});

describe("bare /chat", () => {
  test("moves on to the newest thread", () => {
    expect(views("/chat")).toEqual({ kind: "entry", to: "/chat/newest" });
  });

  test("moves on to a new thread when there is none, or no telling", () => {
    expect(views("/chat", { sessions: [] })).toEqual({
      kind: "entry",
      to: "/chat/new",
    });
    expect(
      views("/chat", { sessions: undefined, sessionsFailed: true }),
    ).toEqual({ kind: "entry", to: "/chat/new" });
  });

  test("waits for the list rather than guessing", () => {
    expect(views("/chat", { sessions: undefined })).toEqual({
      kind: "entry",
      to: null,
    });
  });
});

describe("/chat/new", () => {
  test("is a new thread however many there are, whatever the room last held", () => {
    const s = at("/chat/new", { seat: "older", history: "ready" });
    expect(resolveThread(s)).toEqual({ kind: "new" });
    expect(seatFor(resolveThread(s), s)).toBeNull();
  });

  test("is the thread its first turn created until the URL names it", () => {
    const s = at("/chat/new", { adopted: "c1", seat: "c1" });
    const view = resolveThread(s);
    expect(view).toEqual({ kind: "thread", id: "c1" });
    expect(seatFor(view, s)).toBe("c1");
    expect(redirectFor(s.place, view)).toBe("/chat/c1");
  });

  test("is locked when it is staged as private and the area is shut", () => {
    const s = at("/chat/new", { stagedShut: true, privateLocked: true });
    const view = resolveThread(s);
    expect(view).toEqual({ kind: "locked", id: null });
    expect(seatFor(view, s)).toBeNull();
    expect(redirectFor(s.place, view)).toBeNull();
  });

  test("still gives its URL to a private thread created as the area shut", () => {
    const s = at("/chat/new", {
      stagedShut: true,
      privateLocked: true,
      adopted: "p",
      privateId: "p",
    });
    const view = resolveThread(s);
    expect(view).toEqual({ kind: "locked", id: "p" });
    expect(redirectFor(s.place, view)).toBe("/chat/p");
  });
});

describe("a thread's own URL", () => {
  test("is that thread before anything about it has been read", () => {
    const s = at("/chat/c1", { sessions: undefined });
    expect(resolveThread(s)).toEqual({ kind: "thread", id: "c1" });
    expect(seatFor(resolveThread(s), s)).toBe("c1");
    expect(redirectFor(s.place, resolveThread(s))).toBeNull();
  });

  test("is missing only on the backend's word about this very thread", () => {
    expect(views("/chat/c1", { seat: "c1", history: "missing" })).toEqual({
      kind: "missing",
      id: "c1",
    });
    expect(views("/chat/c1", { seat: "gone", history: "missing" }).kind).toBe(
      "thread",
    );
    expect(views("/chat/c1", { seat: "c1", history: "error" }).kind).toBe(
      "thread",
    );
  });

  test("is locked while its area is shut, and the room lets go of it", () => {
    const s = at("/chat/p", { privateId: "p", privateLocked: true, seat: "p" });
    expect(resolveThread(s)).toEqual({ kind: "locked", id: "p" });
    expect(seatFor(resolveThread(s), s)).toBeNull();
    expect(views("/chat/p", { privateId: "p" }).kind).toBe("thread");
    expect(views("/chat/c1", { privateId: "p", privateLocked: true }).kind) //
      .toBe("thread");
  });
});

describe("another page", () => {
  test("leaves the room on its thread, so a run there keeps streaming", () => {
    const s = at("/calendar", { seat: "c1" });
    expect(seatFor(resolveThread(s), s)).toBeUndefined();
  });

  test("still puts down a private thread when its area shuts", () => {
    const s = at("/calendar", {
      seat: "p",
      privateId: "p",
      privateLocked: true,
    });
    expect(seatFor(resolveThread(s), s)).toBeNull();
  });
});

describe("the tab title", () => {
  test("names the thread, and never a locked one", () => {
    const roof = { title: "Roof", filing: "ordinary" } as const;
    const thread = { kind: "thread", id: "c1" } as const;
    expect(viewTitle(thread, roof)).toBe("Roof");
    expect(viewTitle(thread, { ...roof, title: undefined })).toBeNull();
    expect(viewTitle({ kind: "new" }, roof)).toBe("New thread");
    expect(viewTitle({ kind: "locked", id: "p" }, roof)).toBe("Private thread");
    expect(viewTitle({ kind: "missing", id: "x" }, roof)).toBe(
      "Thread not found",
    );
    expect(viewTitle({ kind: "elsewhere" }, roof)).toBeNull();
  });

  test("never names a private thread, or one that might be", () => {
    const thread = { kind: "thread", id: "p" } as const;
    expect(viewTitle(thread, { title: "Diary", filing: "private" })).toBe(
      "Private thread",
    );
    expect(viewTitle(thread, { title: "Diary", filing: "unknown" })).toBeNull();
  });
});
