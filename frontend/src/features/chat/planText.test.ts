import { describe, expect, test } from "bun:test";
import { planBody, planSections, planSteps } from "./planText";

const plan = {
  title: "Rework the `panel`",
  body: "## Why\n\nIt is narrow.\n\n### Detail\n\nMore.\n\n## The `row` shell\n\nText.",
  steps: ["Add `SurfaceBody`", "Move **every** view\nonto it"],
};

describe("a plan as markdown", () => {
  test("its title heads the body", () => {
    expect(planBody(plan)).toStartWith("# Rework the `panel`\n\n## Why");
  });

  test("its steps are a numbered section, one line each", () => {
    expect(planSteps(plan)).toBe(
      "## Steps\n\n1. Add `SurfaceBody`\n2. Move **every** view onto it",
    );
    expect(planSteps({ ...plan, steps: [] })).toBe("");
  });
});

describe("a plan's sections", () => {
  test("are its top headings and the steps, by their place on the page", () => {
    expect(planSections(plan)).toEqual([
      { title: "Why", index: 1 },
      { title: "The row shell", index: 3 },
      { title: "Steps", index: 4 },
    ]);
  });

  test("a body that never closes its code block still lists the steps", () => {
    const open = { ...plan, body: `${plan.body}\n\n\`\`\`ts\nconst a = 1;` };
    expect(planSections(open).at(-1)?.title).toBe("Steps");
  });

  test("a short plan lists none", () => {
    expect(planSections({ ...plan, body: "## Why\n\nBecause." })).toEqual([]);
    expect(planSections({ title: "t", body: "", steps: [] })).toEqual([]);
  });
});
