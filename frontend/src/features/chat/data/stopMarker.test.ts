import { expect, test } from "bun:test";
import { CONTEXT_OVERFLOW_DETAIL } from "~/lib/stream";
import { OPERATOR_STOP_DETAIL, stopMarker } from "./stopMarker";

test("the operator's own stop reads as theirs, not as a failure", () => {
  // The backend's literal: the wording keys on it.
  expect(OPERATOR_STOP_DETAIL).toBe("cancelled by the operator");
  expect(stopMarker(OPERATOR_STOP_DETAIL)).toEqual({
    text: "Stopped by you",
    byOperator: true,
  });
});

test.each([
  ["cancelled", "Stopped"],
  ["cancelled by a restart", "Stopped by a restart"],
  [
    "cancelled when the platform shut down",
    "Stopped when the platform shut down",
  ],
  ["no activity for 2 minutes", "Stopped: no activity for 2 minutes"],
  [
    "stopped: reached the agent's request limit",
    "Stopped: reached the agent's request limit",
  ],
  ["an unexpected error stopped this turn", "Stopped: something went wrong"],
  [CONTEXT_OVERFLOW_DETAIL, "Stopped: this thread is too long for the model"],
  [undefined, "Stopped: a run limit was reached"],
])("%s reads as %s", (detail, text) => {
  expect(stopMarker(detail)).toEqual({ text, byOperator: false });
});
