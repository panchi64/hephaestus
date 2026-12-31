/** A submitted plan as the two markdown documents the Plan view draws, and their outline. */

import { markdownOutline } from "~/ui";
import type { PlanDocument } from "./model";

type PlanText = Pick<PlanDocument, "title" | "body" | "steps">;

const oneLine = (text: string): string => text.replaceAll(/\s+/g, " ").trim();

/** The title over the body. */
export const planBody = (plan: PlanText): string =>
  `# ${oneLine(plan.title)}\n\n${plan.body}`;

/** The steps, numbered because approving turns them into the task list in this order. Their
 *  own document, so a code fence the body never closed can't swallow them. */
export const planSteps = (plan: PlanText): string =>
  plan.steps.length === 0
    ? ""
    : `## Steps\n\n${plan.steps.map((step, i) => `${i + 1}. ${oneLine(step)}`).join("\n")}`;

export interface PlanSection {
  title: string;
  /** Its place among the headings on the page, the title's included. */
  index: number;
}

/** Fewer sections than this can be seen without a list of them. */
const WORTH_LISTING = 3;

/** The plan's top sections, or none where the plan is short. */
export function planSections(plan: PlanText): PlanSection[] {
  const headings = [
    ...markdownOutline(planBody(plan)),
    ...markdownOutline(planSteps(plan)),
  ].map(({ depth, text }, index) => ({ depth, title: text, index }));
  const inside = headings.slice(1);
  const top = Math.min(...inside.map(({ depth }) => depth));
  const sections = inside
    .filter(({ depth }) => depth === top)
    .map(({ title, index }) => ({ title, index }));
  return sections.length < WORTH_LISTING ? [] : sections;
}
