import { beforeEach, describe, expect, test } from "bun:test";

/* `localStorage` does not exist under `bun test`, so a map-backed stand-in is installed
   before the module is used. The helpers read storage on every call, so a plain import
   after the stub is enough. */
const store = new Map<string, string>();
(globalThis as { localStorage?: unknown }).localStorage = {
  getItem: (key: string) => store.get(key) ?? null,
  setItem: (key: string, value: string) => void store.set(key, value),
  removeItem: (key: string) => void store.delete(key),
  key: (index: number) => [...store.keys()][index] ?? null,
  get length() {
    return store.size;
  },
};

const { keepDraftsInMemory, loadDraft, moveDraft, saveDraft, setDraftHome } =
  await import("./composerDraft");

beforeEach(() => store.clear());

describe("composer drafts", () => {
  test("round-trips a draft, and an empty save removes it", () => {
    saveDraft("chat:a", "hello");
    expect(loadDraft("chat:a")).toBe("hello");
    saveDraft("chat:a", "");
    expect(store.has("heph.draft.chat:a")).toBe(false);
    expect(loadDraft(undefined)).toBe("");
  });
});

const stored = (key: string) => store.get(`heph.draft.${key}`);

describe("where a draft is kept", () => {
  test("moving to memory takes the draft off disk, and moving back returns it", () => {
    saveDraft("h1", "words");
    setDraftHome("h1", "memory");
    expect(stored("h1")).toBeUndefined();
    expect(loadDraft("h1")).toBe("words");
    saveDraft("h1", "more words");
    expect(stored("h1")).toBeUndefined();
    setDraftHome("h1", "storage");
    expect(stored("h1")).toBe("more words");
  });

  test("undecided writes nothing to disk and loses nothing already there", () => {
    saveDraft("h2", "before");
    setDraftHome("h2", "undecided");
    expect(loadDraft("h2")).toBe("before");
    saveDraft("h2", "after");
    expect(stored("h2")).toBe("before");
    setDraftHome("h2", "storage");
    expect(stored("h2")).toBe("after");
    setDraftHome("h2", "undecided");
    saveDraft("h2", "decided");
    expect(stored("h2")).toBe("decided");
  });

  test("nowhere drops the draft and keeps nothing written after", () => {
    saveDraft("h0", "on disk");
    setDraftHome("h0", "nowhere");
    expect(stored("h0")).toBeUndefined();
    saveDraft("h0", "typed late");
    setDraftHome("h0", "undecided");
    expect(loadDraft("h0")).toBe("");
    expect(stored("h0")).toBeUndefined();
  });

  test("a draft cleared while undecided stays cleared", () => {
    saveDraft("h3", "before");
    setDraftHome("h3", "undecided");
    saveDraft("h3", "");
    expect(loadDraft("h3")).toBe("");
    setDraftHome("h3", "storage");
    expect(stored("h3")).toBeUndefined();
  });

  test("a prefix kept in memory drops what was stored under it, and only that", () => {
    saveDraft("quiet:1", "old");
    saveDraft("loud:1", "kept");
    keepDraftsInMemory("quiet:");
    expect([...store.values()]).toEqual(["kept"]);
    saveDraft("quiet:2", "new");
    expect([...store.values()]).toEqual(["kept"]);
    expect(loadDraft("quiet:2")).toBe("new");
  });

  test("a move out of memory stays in memory", () => {
    saveDraft("quiet:3", "hush");
    moveDraft("quiet:3", "h4");
    expect(loadDraft("h4")).toBe("hush");
    expect(stored("h4")).toBeUndefined();
  });
});

/* The case this exists for: a new thread is typed into under `chat:new`, the stream
   binds its real id, and the room re-keys to `chat:<id>`. Without the move the draft
   the operator is still writing vanishes on the key change. */
describe("moveDraft", () => {
  test("moves the draft and clears the source", () => {
    saveDraft("chat:new", "half a thought");
    moveDraft("chat:new", "chat:42");
    expect(loadDraft("chat:42")).toBe("half a thought");
    expect(loadDraft("chat:new")).toBe("");
  });

  test("is a no-op when the source is empty or whitespace", () => {
    saveDraft("chat:new", "   ");
    moveDraft("chat:new", "chat:42");
    expect(loadDraft("chat:42")).toBe("");
    // Left alone rather than cleared: nothing was carried, so nothing is owed.
    expect(loadDraft("chat:new")).toBe("   ");
  });

  test("never overwrites a draft already under the destination", () => {
    // Both are the operator's; replacing one with the other loses one.
    saveDraft("chat:new", "incoming");
    saveDraft("chat:42", "already here");
    moveDraft("chat:new", "chat:42");
    expect(loadDraft("chat:42")).toBe("already here");
    expect(loadDraft("chat:new")).toBe("incoming");
  });

  test("moving a key onto itself keeps the draft", () => {
    saveDraft("chat:42", "stay");
    moveDraft("chat:42", "chat:42");
    expect(loadDraft("chat:42")).toBe("stay");
  });
});
