import { expect, test } from "bun:test";
import { countStatus } from "./StatusFlag";

test("a count of what is working is green only once something is", () => {
  expect(countStatus(0)).toBe("idle");
  expect(countStatus(1)).toBe("nominal");
});
