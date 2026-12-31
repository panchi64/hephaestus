import { describe, expect, test } from "bun:test";
import { groupBlocks, type TrailEntry } from "./blocks";
import type { AssistantBlock } from "./model";
import { foldedCount, workUnits, type WorkUnit } from "./workFold";

const steps = (id: string, status: "ok" | "running" = "ok"): TrailEntry => {
  const block: AssistantBlock = {
    id,
    kind: "tool",
    tool: { id, name: "files_read_file", args: "", status },
  };
  const groups = groupBlocks([block]);
  return { kind: "steps", id, groups, rows: groups };
};
const note = (id: string): TrailEntry => ({
  kind: "note",
  id,
  group: groupBlocks([{ id, kind: "text", text: "Checking." }])[0],
});

const unit = (id: string, live = false): WorkUnit => ({
  id,
  entries: [],
  live,
});
const TALL = 40;
const fold = (units: WorkUnit[], budget: number, already = 0): number =>
  foldedCount(units, () => TALL, budget, already);

describe("workUnits", () => {
  test("a remark goes with the steps it led to", () => {
    const units = workUnits(
      [steps("a"), note("n"), steps("b"), note("m"), note("o"), steps("c")],
      { live: true },
    );
    expect(units.map(({ entries }) => entries.map(({ id }) => id))).toEqual([
      ["a"],
      ["n", "b"],
      ["m"],
      ["o", "c"],
    ]);
  });

  test("a unit is live while one of its steps is", () => {
    const trail = [note("n"), steps("a"), note("m"), steps("b", "running")];
    const live = (running: boolean) =>
      workUnits(trail, { live: running }).map((each) => each.live);
    expect(live(true)).toEqual([false, true]);
    expect(live(false)).toEqual([false, false]);
  });
});

describe("foldedCount", () => {
  const five = ["a", "b", "c", "d", "e"].map((id) => unit(id));

  test("nothing folds while the rows fit", () => {
    expect(fold(five, 5 * TALL)).toBe(0);
  });

  test("past the budget the fewest that fit it fold, oldest first", () => {
    expect(fold(five, 5 * TALL - 1)).toBe(1);
    expect(fold(five, 2 * TALL)).toBe(3);
  });

  test("the newest settled unit and any live one stay, however little room there is", () => {
    expect(fold(five, 0)).toBe(4);
    expect(fold([...five, unit("now", true)], 0)).toBe(4);
    expect(fold([unit("a"), unit("now", true), unit("b")], 0)).toBe(1);
    expect(fold([unit("now", true)], 0)).toBe(0);
    expect(fold([], 0)).toBe(0);
  });

  test("what has folded stays folded when room comes back", () => {
    expect(fold(five, 5 * TALL, 3)).toBe(3);
  });
});
