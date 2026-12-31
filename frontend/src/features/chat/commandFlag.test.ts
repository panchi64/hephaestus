import { describe, expect, test } from "bun:test";
import { commandOutcome, tailLines } from "./commandFlag";

describe("how a command ended", () => {
  test("a failure says its exit code", () => {
    expect(commandOutcome({ phase: "error", exitCode: 1 })).toEqual({
      status: "alert",
      label: "Failed · exit 1",
    });
  });

  test("a success, or a command with no code, says the state alone", () => {
    expect(commandOutcome({ phase: "ok", exitCode: 0 }).label).toBe("Done");
    expect(commandOutcome({ phase: "error", exitCode: null }).label).toBe(
      "Failed",
    );
    expect(commandOutcome({ phase: "running" }).label).toBe("Running");
  });

  test("a timeout outranks the phase", () => {
    expect(
      commandOutcome({ phase: "error", exitCode: null, timedOut: true }),
    ).toEqual({ status: "alert", label: "Timed out" });
  });
});

describe("the end of the output", () => {
  test("keeps the last lines and counts them all", () => {
    expect(tailLines("a\nb\nc\nd\n", 2)).toEqual({
      tail: "c\nd",
      lines: 4,
      cut: true,
    });
  });

  test("short output is whole, its trailing newline not a line", () => {
    expect(tailLines("a\nb\n", 12)).toEqual({
      tail: "a\nb",
      lines: 2,
      cut: false,
    });
  });

  test("one enormous line is cut too", () => {
    const { tail, lines, cut } = tailLines(`${"x".repeat(96_000)}END`, 12);
    expect(tail).toEndWith("END");
    expect(tail.length).toBeLessThan(5000);
    expect({ lines, cut }).toEqual({ lines: 1, cut: true });
  });
});
