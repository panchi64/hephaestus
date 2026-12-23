import { afterEach, describe, expect, test } from "bun:test";
import { playSequence, sequenceStarts } from "./sequence";

const ones = (n: number): number[] => Array.from({ length: n }, () => 1);

describe("when each item starts", () => {
  test("a short run keeps the 24ms step", () => {
    expect(sequenceStarts(ones(4), 4)).toEqual([0, 24, 48, 72]);
  });

  test("one item starts at once", () => {
    expect(sequenceStarts([1], 1)).toEqual([0]);
  });

  test("a long run tightens its step and never takes longer", () => {
    const starts = sequenceStarts(ones(40), 40);
    expect(starts.at(-1)).toBe(320);
    expect(starts).toEqual(starts.toSorted((a, b) => a - b));
  });

  test("what is below the fold starts with the last item in view", () => {
    const starts = sequenceStarts(ones(60), 5);
    expect(starts.slice(0, 5)).toEqual([0, 24, 48, 72, 96]);
    expect(new Set(starts.slice(5))).toEqual(new Set([96]));
  });

  test("an item can hold more than one place, or share one", () => {
    expect(sequenceStarts([2, 1, 0, 1], 4)).toEqual([0, 48, 72, 72]);
  });
});

describe("playing", () => {
  const real = {
    document: globalThis.document,
    matchMedia: globalThis.matchMedia,
  };
  afterEach(() => {
    Object.assign(globalThis, real);
  });

  /** `count` rows of 32px in a list 320px tall, as marked after a play. */
  function play(count: number, { hidden = false, reduced = false } = {}) {
    Object.assign(globalThis, {
      document: { hidden },
      matchMedia: () => ({ matches: reduced }),
    });
    const box = (top: number, height: number) => ({
      dataset: {} as DOMStringMap,
      style: { setProperty() {}, removeProperty() {} },
      getBoundingClientRect: () => ({ top, bottom: top + height, height }),
    });
    const rows = Array.from({ length: count }, (_, i) => box(i * 32, 32));
    playSequence(
      rows.map((el) => ({ el: el as unknown as HTMLElement, as: "row" })),
      box(0, 320) as unknown as HTMLElement,
    );
    return rows.filter((row) => row.dataset.arriving === "row").length;
  }

  test("marks what is in view and a screenful past it, however long the list", () => {
    expect(play(5)).toBe(5);
    expect(play(500)).toBe(20);
  });

  test("never on a hidden tab, nor under reduced motion", () => {
    expect(play(5, { hidden: true })).toBe(0);
    expect(play(5, { reduced: true })).toBe(0);
  });
});
