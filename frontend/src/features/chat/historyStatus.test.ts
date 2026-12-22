import { describe, expect, test } from "bun:test";
import {
  historyFailure,
  historyStatus,
  type HistoryFailure,
} from "./historyStatus";

const read = (
  failure: HistoryFailure | null,
  holdsThisThread = false,
  id: string | null = "c1",
) => historyStatus({ id, failure, holdsThisThread });

describe("the open thread's history", () => {
  test("a thread with no id has nothing to read", () => {
    expect(read(null, true, null)).toBe("idle");
    expect(read("error", false, null)).toBe("idle");
  });

  test("is loading from the click until the answer lands, not empty", () => {
    expect(read(null)).toBe("loading");
  });

  test("is ready once the answer is this thread's own", () => {
    expect(read(null, true)).toBe("ready");
  });

  test("a failed read says why, even over a value from before", () => {
    expect(read("error")).toBe("error");
    expect(read("missing", true)).toBe("missing");
    expect(read("locked")).toBe("locked");
  });
});

describe("why a read failed", () => {
  test("only the backend's 404 means there is no such thread", () => {
    expect(historyFailure({ status: 404, detail: "not found" })).toBe(
      "missing",
    );
    expect(historyFailure({ status: 500, detail: "boom" })).toBe("error");
    expect(historyFailure(new TypeError("Failed to fetch"))).toBe("error");
  });

  test("a private thread's refusal is not any other 403", () => {
    expect(historyFailure({ status: 403, detail: "private_locked" })).toBe(
      "locked",
    );
    expect(historyFailure({ status: 403, detail: "forbidden" })).toBe("error");
  });
});
