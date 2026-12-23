import { describe, expect, test } from "bun:test";
import { decodeModelValue, encodeModelValue, sameSelection } from "./selection";

const a = { endpointId: "ep1", model: "m1" };

describe("sameSelection", () => {
  test("compares by value, not identity", () => {
    expect(sameSelection(a, { ...a })).toBe(true);
  });

  test("differs on either field", () => {
    expect(sameSelection(a, { ...a, model: "m2" })).toBe(false);
    expect(sameSelection(a, { ...a, endpointId: "ep2" })).toBe(false);
  });

  test("no pick matches only no pick", () => {
    expect(sameSelection(null, null)).toBe(true);
    expect(sameSelection(a, null)).toBe(false);
    expect(sameSelection(null, a)).toBe(false);
  });
});

describe("the picker value", () => {
  test("round-trips a model id containing the separator", () => {
    const sel = { endpointId: "ep1", model: "org::model" };
    expect(decodeModelValue(encodeModelValue(sel))).toEqual(sel);
  });

  test("a malformed value names nothing", () => {
    for (const value of ["", "ep1", "::m1", "ep1::"])
      expect(decodeModelValue(value)).toBeNull();
  });
});
