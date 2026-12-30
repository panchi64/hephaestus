import type { WorkKind } from "~/ui";
import { runningTools } from "./blocks";
import { isAnswered, type AssistantBlock } from "./model";
import { toolPresentation } from "./toolPresentation";
import { workOf } from "./toolWork";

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

export interface LiveLine {
  words: string;
  /** The kind of work, for its pattern. Absent while it waits or retries. */
  work?: WorkKind;
  /** What a lone call is about: a path, a query. */
  detail?: string;
}

/** What a live turn is doing right now, in a few words. Calls go out in parallel, so every
 *  running one counts before the trailing block does. */
export function liveLine(
  blocks: AssistantBlock[] | undefined,
  retrying = false,
): LiveLine {
  const waiting = waitingFor(blocks);
  if (waiting) return { words: WAITING_LINE[waiting] };
  if (retrying) return { words: "Retrying" };
  const running = runningTools(blocks);
  if (running.length > 0) {
    const kinds = new Set(running.map((tool) => workOf(tool.name)));
    const [work] = kinds;
    return {
      words:
        running.length > 1
          ? `Running ${running.length} tools`
          : `Running ${toolPresentation(running[0].name).label}`,
      work: kinds.size === 1 ? work : "run",
      ...(running.length === 1 && running[0].detail
        ? { detail: running[0].detail }
        : {}),
    };
  }
  const last = blocks?.at(-1);
  if (!last) return { words: "Starting", work: "think" };
  switch (last.kind) {
    case "thinking":
      return { words: "Thinking", work: "think" };
    case "text":
      return { words: "Writing", work: "write" };
    case "context":
      return { words: "Assembling context", work: "read" };
    case "host_command":
      return last.command.phase === "running"
        ? { words: "Running a command", work: "run" }
        : { words: "Working", work: "think" };
    case "view_version":
      return { words: "Updating view", work: "write" };
    case "view_live":
      return { words: "Starting live view", work: "run" };
    default:
      // The step is over, and the model has its result.
      return { words: "Working", work: "think" };
  }
}
