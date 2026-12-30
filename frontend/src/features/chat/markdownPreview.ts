import { firstLine } from "./toolSummary";

const BLOCK_MARKER = /^\s{0,3}(?:#{1,6}\s+|>\s?|[-*+]\s+|\d+[.)]\s+)/;
const RULE_OR_FENCE = /^\s{0,3}(?:`{3,}|~{3,}|[-*_](?:\s*[-*_]){2,}\s*$)/;
const LINK = /!?\[([^\]]*)\]\([^)]*\)/g;
// No single `_`: it would eat the underscores of a snake_case word.
const EMPHASIS = /(\*\*|__|\*|~~|`)(\S(?:.*?\S)?)\1/g;

function plainLine(line: string): string {
  if (RULE_OR_FENCE.test(line)) return "";
  return line
    .replace(BLOCK_MARKER, "")
    .replace(LINK, "$1")
    .replace(EMPHASIS, "$2")
    .trim();
}

const CODE_SPAN = /(`[^`]+`)/;
/** Paired, and opening a word, so the `**` of an unquoted glob is left alone. */
const STRONG = /(?<![\w/*])\*\*(\S(?:.*?\S)?)\*\*/g;

/** A text without its bold marks, its code spans untouched. */
export const withoutStrong = (markdown: string): string =>
  markdown
    .split(CODE_SPAN)
    .map((part, i) => (i % 2 === 1 ? part : part.replace(STRONG, "$1")))
    .join("");

/** `report_heading` in `backend/services/subagents/report.py`: who reports, then how it
 *  ended. */
const REPORT_HEADING = /^`[^`\n]+`(?: \([^\n]*\))?: ([^\n]+)\.(?:\n|$)/;

/** A report's preview without the name its row already carries. How it ended leads, unless
 *  it simply finished. */
export function reportPreview(report: string): string {
  const status = REPORT_HEADING.exec(report)?.[1];
  const body = markdownPreview(report.replace(REPORT_HEADING, ""));
  return [status === "done" ? undefined : status, body]
    .filter(Boolean)
    .join(" · ");
}

/** The first line of a markdown text with its syntax stripped, as a one-row preview. */
export function markdownPreview(markdown: string): string | undefined {
  const line = markdown
    .split("\n")
    .map(plainLine)
    .find((l) => l.length > 0);
  return line ? firstLine(line) : undefined;
}
