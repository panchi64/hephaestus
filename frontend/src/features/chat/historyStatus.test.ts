import { describe, expect, test } from "bun:test";
import { historyStatus } from "./historyStatus";

/**
 * What the transcript is told while a thread's history is on its way, and after it
 * fails. The case that started this: every one of these used to read as "nothing said
 * yet", and a failed read stayed that way for good.
 */

const read = (
  failed: boolean,
  holdsThisThread = false,
  id: string | null = "c1",
) => historyStatus({ id, failed, holdsThisThread });

describe("the open thread's history", () => {
  test("a thread with no id has nothing to read", () => {
    expect(read(false, true, null)).toBe("idle");
    expect(read(false, false, null)).toBe("idle");
  });

  test("is loading from the click until the answer lands, not empty", () => {
    expect(read(false, false)).toBe("loading");
  });

  test("is ready once the answer is this thread's own", () => {
    expect(read(false, true)).toBe("ready");
  });

  test("a failed read is an error, which is what offers the retry", () => {
    expect(read(true, false)).toBe("error");
  });

  test("load, fail, retry, succeed — each step reads as itself", () => {
    const steps: [boolean, boolean][] = [
      [false, false],
      [true, false],
      [false, false],
      [false, true],
    ];
    expect(steps.map(([failed, holds]) => read(failed, holds))).toEqual([
      "loading",
      "error",
      "loading",
      "ready",
    ]);
  });
});
