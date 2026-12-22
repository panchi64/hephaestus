import { describe, expect, it } from "bun:test";
import { blankForm, formErrors, formSnapshot, toTaskInput } from "./formState";

describe("formSnapshot", () => {
  it("changes with a field the operator edits, not with what the form reports", () => {
    const form = blankForm();
    const clean = formSnapshot(form);
    expect(
      formSnapshot({ ...form, parseError: "no", upcoming: ["2026-12-22"] }),
    ).toBe(clean);
    expect(formSnapshot({ ...form, title: "Digest" })).not.toBe(clean);
    expect(formSnapshot({ ...form, scopes: new Set(["shell"]) })).not.toBe(
      clean,
    );
  });
});

describe("formErrors", () => {
  it("asks for a title and a well-formed schedule", () => {
    expect(formErrors(blankForm())).toEqual({
      titleError: "Enter a title.",
      scheduleError: "Enter five space-separated fields, such as 0 8 * * *.",
    });
    expect(
      formErrors({ ...blankForm(), title: "x", scheduleType: "webhook" }),
    ).toEqual({ titleError: "", scheduleError: "" });
  });
});

describe("toTaskInput", () => {
  it("drops a reminder's agent and pre-authorizations", () => {
    const input = toTaskInput({
      ...blankForm(),
      kind: "reminder",
      title: " Water ",
      agent: "reviewer",
      scopes: new Set(["shell"]),
      scheduleType: "interval",
      intervalValue: "2",
    });
    expect(input.title).toBe("Water");
    expect(input.agentName).toBeNull();
    expect(input.preAuthorized).toEqual([]);
    expect(input.schedule.everySeconds).toBe(7200);
  });
});
