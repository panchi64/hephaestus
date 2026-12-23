import { describe, expect, test } from "bun:test";
import {
  DEFAULT_PERMISSION_LEVEL,
  PERMISSION_LEVELS,
  STRICTEST_PERMISSION_LEVEL,
} from "./model";
import { seatPermission, type PermissionSeatInput } from "./permissionSeat";

const seat = (input: Partial<PermissionSeatInput>) =>
  seatPermission({
    currentId: null,
    owner: null,
    stored: undefined,
    known: undefined,
    ...input,
  });

describe("a thread's level never rides another thread's send", () => {
  test("opening a different thread drops to the strictest before its history lands", () => {
    // Sent before the fetch answers, thread A's level would be stored on thread B.
    expect(seat({ currentId: "B", owner: "A" })).toEqual({
      owner: "B",
      level: STRICTEST_PERMISSION_LEVEL,
      provisional: true,
    });
  });

  test("and the fallback is the narrowest level, not the default one", () => {
    expect(STRICTEST_PERMISSION_LEVEL).toBe(PERMISSION_LEVELS[0].id);
    expect(STRICTEST_PERMISSION_LEVEL).not.toBe(DEFAULT_PERMISSION_LEVEL);
  });

  test("the same window opening from a staged composer", () => {
    expect(seat({ currentId: "B", owner: null })).toEqual({
      owner: "B",
      level: STRICTEST_PERMISSION_LEVEL,
      provisional: true,
    });
  });

  test("the loaded thread's own level wins once it arrives", () => {
    expect(seat({ currentId: "B", owner: "B", stored: "plan" })).toEqual({
      owner: "B",
      level: "plan",
      provisional: false,
    });
  });

  test("a level known from an earlier visit is seated again on return", () => {
    expect(
      seat({ currentId: "B", owner: "A", stored: "plan", known: "plan" }),
    ).toEqual({ owner: "B", level: "plan", provisional: false });
  });

  test("starting a new thread returns to the default", () => {
    // No stored level is coming, so the control must not stay pending.
    expect(seat({ currentId: null, owner: "A" })).toEqual({
      owner: null,
      level: DEFAULT_PERMISSION_LEVEL,
      provisional: false,
    });
  });
});

describe("a level the operator chose for the thread on screen is left alone", () => {
  test("nothing to re-seat while the same thread is open", () => {
    expect(seat({ currentId: "B", owner: "B" })).toBeNull();
  });

  test("a re-read that says what was known already", () => {
    expect(
      seat({ currentId: "B", owner: "B", stored: "auto", known: "auto" }),
    ).toBeNull();
  });

  test("but not one that says the level has moved", () => {
    expect(
      seat({ currentId: "B", owner: "B", stored: "plan", known: "auto" }),
    ).toEqual({ owner: "B", level: "plan", provisional: false });
  });

  test("a staged thread keeps what was staged on it", () => {
    expect(seat({ currentId: null, owner: null })).toBeNull();
  });

  test("and keeps it through the adoption of a backend id", () => {
    expect(seat({ currentId: "new-id", owner: "new-id" })).toBeNull();
  });
});
