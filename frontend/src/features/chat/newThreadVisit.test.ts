import { describe, expect, test } from "bun:test";
import { makeVisit, visitOf } from "./newThreadVisit";

describe("a new thread's draft", () => {
  test("is shared by one new thread after another, but never with a private one", () => {
    expect(makeVisit({}).draft).toBe(makeVisit({}).draft);
    expect(makeVisit({ private: true }).draft).not.toBe(makeVisit({}).draft);
  });

  test("is its own while the shared one belongs to a message still out", () => {
    const first = makeVisit({});
    const second = makeVisit({ waiting: [first] });
    expect(second.draft).not.toBe(first.draft);
    expect(makeVisit({ waiting: [second] }).draft).toBe(first.draft);
    expect(makeVisit({ ownDraft: true }).draft).not.toBe(first.draft);
  });
});

describe("the visit in a history entry", () => {
  test("survives the browser's copy of it", () => {
    const visit = makeVisit({ projectId: "p1", private: true });
    expect(visitOf({ ...structuredClone(visit), _depth: 3 })).toEqual(visit);
  });

  test("is absent from an entry someone else made", () => {
    expect(visitOf(undefined)).toBeNull();
    expect(visitOf({ _depth: 3 })).toBeNull();
    expect(visitOf({ visit: 1, private: false, draft: "x" })).toBeNull();
  });
});
