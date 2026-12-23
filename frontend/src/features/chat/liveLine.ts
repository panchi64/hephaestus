import { runningTools } from "./blocks";
import { isAnswered, type AssistantBlock } from "./model";
import { toolPresentation } from "./toolPresentation";

/** What the turn waits on the operator for. Read before the running calls: the call that
 *  asked is still running until it is answered. */
export function waitingFor(
  blocks: readonly AssistantBlock[] = [],
): "question" | "approval" | undefined {
  if (blocks.some((b) => b.kind === "question" && !isAnswered(b.question)))
    return "question";
  if (
    blocks.some(
      (b) =>
        b.kind === "approval" ||
        (b.kind === "host_command" && b.command.phase === "pending"),
    )
  )
    return "approval";
  return undefined;
}

const WAITING_LINE = {
  question: "Waiting for your answer",
  approval: "Waiting for your approval",
};

/** What a live turn is doing right now, in a few words. Calls go out in parallel, so every
 *  running one counts before the trailing block does. */
export function liveLine(
  blocks: AssistantBlock[] | undefined,
  retrying = false,
): string {
  const waiting = waitingFor(blocks);
  if (waiting) return WAITING_LINE[waiting];
  if (retrying) return "Retrying";
  const running = runningTools(blocks);
  if (running.length > 1) return `Running ${running.length} tools`;
  if (running.length === 1)
    return `Running ${toolPresentation(running[0].name).label}`;
  const last = blocks?.at(-1);
  if (!last) return "Starting";
  switch (last.kind) {
    case "thinking":
      return "Thinking";
    case "text":
      return "Writing";
    case "context":
      return "Assembling context";
    case "host_command":
      return last.command.phase === "running" ? "Running a command" : "Working";
    case "view_version":
      return "Updating view";
    case "view_live":
      return "Starting live view";
    default:
      return "Working";
  }
}
