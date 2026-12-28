import type { EmailMessage } from "./model";

/** Below this many characters, a summary is about as long as the message itself. */
export const SUMMARY_MIN_BODY = 400;

/** The summary to show above a message, or null when reading the message is as quick. */
export function shownSummary(
  message: Pick<EmailMessage, "body" | "summary">,
): string | null {
  const summary = message.summary.trim();
  return summary && message.body.trim().length >= SUMMARY_MIN_BODY
    ? summary
    : null;
}
