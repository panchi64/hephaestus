import { describe, expect, test } from "bun:test";
import { toolSummary } from "./model";

describe("toolSummary", () => {
  test("keeps the first sentence of the first paragraph", () => {
    expect(toolSummary("Stop a command. It dies.\n\nMore.")).toBe(
      "Stop a command.",
    );
    expect(toolSummary("Creates `a.b` files")).toBe("Creates `a.b` files");
  });

  test("passes over an opening sentence that says nothing of the tool", () => {
    expect(
      toolSummary(
        "Acts as the operator in their signed-in browser, so it asks them first. Click an element.",
      ),
    ).toBe("Click an element.");
    expect(toolSummary("The browser is the operator's, signed in.")).toBe(
      "The browser is the operator's, signed in.",
    );
  });
});
