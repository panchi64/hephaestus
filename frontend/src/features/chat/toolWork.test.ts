import { describe, expect, test } from "bun:test";
import { CATEGORY_ICONS, categoryOf } from "./toolPresentation";
import { CATEGORY_WORK, TOOL_WORK, workOf } from "./toolWork";

describe("the kind of work a tool is", () => {
  test("every category has one", () => {
    expect(Object.keys(CATEGORY_WORK).sort()).toEqual(
      Object.keys(CATEGORY_ICONS).sort(),
    );
  });

  test("a tool is listed only where it differs from its category", () => {
    const repeats = Object.entries(TOOL_WORK).filter(
      ([name, work]) => CATEGORY_WORK[categoryOf(name)] === work,
    );
    expect(repeats).toEqual([]);
  });

  test("a write in a family that mostly reads is writing", () => {
    expect(workOf("files_read_file")).toBe("read");
    expect(workOf("files_edit_file")).toBe("write");
    expect(workOf("files_grep")).toBe("search");
    expect(workOf("mail_read")).toBe("read");
    expect(workOf("mail_send")).toBe("send");
  });

  test("a connector's tool, or one from nowhere, is running something", () => {
    expect(workOf("external_linear_create_issue")).toBe("run");
    expect(workOf("standalone")).toBe("run");
    expect(workOf("constructor")).toBe("run");
  });
});
