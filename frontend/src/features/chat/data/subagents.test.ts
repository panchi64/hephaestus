import { describe, expect, test } from "bun:test";
import { modelText, subagentName, subagentShortName } from "./subagents";

describe("what a sub-agent is called", () => {
  const brax = { callsign: "BRAX", handle: "auth-helper-finder" };

  test("callsign, then the job it was named for", () => {
    expect(subagentName(brax)).toBe("BRAX · auth-helper-finder");
    expect(subagentShortName(brax)).toBe("BRAX");
  });

  test("the job alone on a row written before callsigns", () => {
    const old = { callsign: "", handle: "auth-helper-finder" };
    expect(subagentName(old)).toBe("auth-helper-finder");
    expect(subagentShortName(old)).toBe("auth-helper-finder");
  });
});

describe("a sub-agent's model line", () => {
  test("names the model and what chose it", () => {
    expect(modelText({ model: "local/qwen3", modelSource: "pin" })).toBe(
      "local/qwen3 · pinned",
    );
    expect(modelText({ model: "cloud/opus", modelSource: "spawn" })).toBe(
      "cloud/opus · chosen at launch",
    );
  });

  test("is empty on a row written before models were recorded", () => {
    expect(modelText({ model: "", modelSource: "" })).toBe("");
  });
});
