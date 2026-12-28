import { expect, test } from "bun:test";
import { shownSummary, SUMMARY_MIN_BODY } from "./summary";

const long = "x".repeat(SUMMARY_MIN_BODY);

test("a long message shows its summary", () => {
  expect(shownSummary({ body: long, summary: " Pay by Friday. " })).toBe(
    "Pay by Friday.",
  );
});

test("a short one doesn't, however much blank space pads it", () => {
  const short = long.slice(1);
  expect(shownSummary({ body: short, summary: "Pay." })).toBeNull();
  expect(shownSummary({ body: `${short}\n\n\n`, summary: "Pay." })).toBeNull();
});

test("a message without a summary shows none", () => {
  expect(shownSummary({ body: long, summary: " " })).toBeNull();
});
