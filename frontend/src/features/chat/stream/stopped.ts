import { OPERATOR_STOP_DETAIL } from "../data/stopMarker";
import type { AssistantBlock, ChatMessage } from "../model";
import { dropPreparing } from "./patch";

/** Whether the backend records an answer for a turn stopped here. It keeps text and calls;
 *  reasoning alone, and a call whose arguments were still arriving, leave nothing. */
export function keepsAnswer(m: ChatMessage): boolean {
  return (m.blocks ?? []).some(keepsBlock);
}

function keepsBlock(block: AssistantBlock): boolean {
  switch (block.kind) {
    case "text":
      return block.text.trim() !== "";
    case "thinking":
    case "context":
      return false;
    case "tool":
      return block.tool.status !== "preparing";
    default:
      return true;
  }
}

/** Settle the turn streaming into `id`, stopped by the operator, marking the row the backend
 *  marks: the run's first answer, or the prompt when nothing was written. */
export function markStopped(messages: ChatMessage[], id: string): void {
  const at = messages.findIndex((m) => m.id === id);
  if (at < 0) return;
  const target = messages[at];
  dropPreparing(target);
  if (target.role !== "assistant") return;
  // A message sent mid-run splits its answer into several rows sharing one run id.
  const first = target.runId
    ? messages.findIndex(
        (m) => m.role === "assistant" && m.runId === target.runId,
      )
    : at;
  const marked =
    messages
      .slice(first, at + 1)
      .find((m) => m.role === "assistant" && keepsAnswer(m)) ??
    messages.slice(0, first).findLast((m) => m.role !== "compaction");
  if (!marked) return;
  marked.blocked = true;
  marked.blockedDetail = OPERATOR_STOP_DETAIL;
}
