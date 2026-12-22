import { describe, expect, test } from "bun:test";
import type { ChatSummary } from "./model";
import {
  PRIVATE_SECTION,
  createRailArrivals,
  type DrawnSection,
} from "./railArrivals";

const thread = (id: string, isPrivate = false): ChatSummary => ({
  id,
  title: id,
  updatedAt: "2026-12-22T00:00:00Z",
  createdAt: "2026-12-22T00:00:00Z",
  messageCount: 1,
  private: isPrivate,
});

/** Ordinary threads under Today and private ones under Private, as the rail draws them. */
const drawn = (list: ChatSummary[]): DrawnSection[] => [
  { key: "today", rows: list.filter((s) => !s.private).map((s) => s.id) },
  {
    key: PRIVATE_SECTION,
    rows: list.filter((s) => s.private).map((s) => s.id),
  },
];

function rail() {
  const arrivals = createRailArrivals();
  const read = (
    list: ChatSummary[],
    { open = false, sections = drawn(list) } = {},
  ) => {
    const arrival = arrivals.read(list, sections, open);
    return {
      rows: list.map((s) => s.id).filter(arrival.row),
      headings: sections
        .map(({ key }) => [key, arrival.heading(key)])
        .filter(([, how]) => how),
    };
  };
  return { read, lock: arrivals.lock };
}

const NOTHING = { rows: [], headings: [] };
const [a, b, c] = ["a", "b", "c"].map((id) => thread(id));
const [p, q] = ["p", "q"].map((id) => thread(id, true));

describe("plays", () => {
  test("every heading and row the first time the list appears", () => {
    expect(rail().read([a, b])).toEqual({
      rows: ["a", "b"],
      headings: [
        ["today", "new"],
        [PRIVATE_SECTION, "new"],
      ],
    });
  });

  test("the private section alone each time its area is opened", () => {
    const { read, lock } = rail();
    read([a]);
    const unlocked = {
      rows: ["p", "q"],
      headings: [[PRIVATE_SECTION, "relit"]],
    };
    expect(read([p, a, q], { open: true })).toEqual(unlocked);
    lock();
    expect(read([a])).toEqual(NOTHING);
    expect(read([p, a, q], { open: true })).toEqual(unlocked);
  });

  test("the private section again when the lock reached the list first", () => {
    const { read, lock } = rail();
    read([a, p], { open: true });
    read([a]);
    lock();
    expect(read([a, p], { open: true }).rows).toEqual(["p"]);
  });

  test("a thread that left the area while it was shut, alone", () => {
    const { read, lock } = rail();
    read([a, p, q], { open: true });
    lock();
    read([a]);
    expect(read([thread("p"), a])).toEqual({ rows: ["p"], headings: [] });
  });

  test("a single new thread, alone", () => {
    const { read } = rail();
    read([a, b]);
    expect(read([c, a, b])).toEqual({ rows: ["c"], headings: [] });
  });

  test("a new private thread, alone, even in an empty area", () => {
    const { read } = rail();
    read([a], { open: true });
    expect(read([p, a], { open: true })).toEqual({ rows: ["p"], headings: [] });
  });

  test("a heading that arrives with its first thread", () => {
    const { read } = rail();
    read([a], { sections: [{ key: "yesterday", rows: ["a"] }] });
    expect(
      read([b, a], {
        sections: [
          { key: "today", rows: ["b"] },
          { key: "yesterday", rows: ["a"] },
        ],
      }),
    ).toEqual({ rows: ["b"], headings: [["today", "new"]] });
  });
});

describe("never plays", () => {
  test("a poll or a re-read", () => {
    const { read } = rail();
    read([a, b]);
    expect(read([thread("a"), thread("b")])).toEqual(NOTHING);
  });

  test("a reorder, or a row moving under another heading", () => {
    const { read } = rail();
    read([a, b]);
    expect(read([b, a])).toEqual(NOTHING);
    expect(
      read([b, a], {
        sections: [
          { key: "pinned", rows: ["b"] },
          { key: "today", rows: ["a"] },
        ],
      }),
    ).toEqual(NOTHING);
  });

  test("a search, or clearing it", () => {
    const { read } = rail();
    read([a, b]);
    expect(read([a, b], { sections: [{ key: "today", rows: ["a"] }] })).toEqual(
      NOTHING,
    );
    expect(read([a, b])).toEqual(NOTHING);
  });

  test("a project switched back to rows already seen", () => {
    const { read } = rail();
    read([a, b]);
    read([c]);
    expect(read([a, b])).toEqual(NOTHING);
  });

  test("the area shutting, or an ordinary thread at an unlock", () => {
    const { read, lock } = rail();
    read([a, p], { open: true });
    lock();
    expect(read([a])).toEqual(NOTHING);
    expect(read([a, p], { open: true }).rows).not.toContain("a");
  });

  test("a thread filed under Private while the area is open", () => {
    const { read } = rail();
    read([a, b], { open: true });
    expect(read([a, thread("b", true)], { open: true })).toEqual(NOTHING);
  });
});
