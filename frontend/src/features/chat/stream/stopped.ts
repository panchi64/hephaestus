import { OPERATOR_STOP_DETAIL } from "../data/stopMarker";
import type { AssistantBlock, ChatMessage } from "../model";
import { dropPreparing, isLiveId } from "./patch";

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

/** Settle the turn streaming into `id`, stopped for the reason `detail` gives, marking the row
 *  the backend marks: the run's first answer, or the prompt when nothing was written. False
 *  when only the backend can say how the thread reads now: a regenerate or an edit that wrote
 *  nothing goes back to the answer it had, which is no longer here. `onMarked` gets the row's
 *  id. */
export function markStopped(
  messages: ChatMessage[],
  id: string,
  detail = OPERATOR_STOP_DETAIL,
  onMarked?: (id: string) => void,
): boolean {
  const at = messages.findIndex((m) => m.id === id);
  if (at < 0) return true;
  const target = messages[at];
  dropPreparing(target);
  if (target.role !== "assistant") return true;
  // A message sent mid-run splits its answer into several rows sharing one run id.
  const first = target.runId
    ? messages.findIndex(
        (m) => m.role === "assistant" && m.runId === target.runId,
      )
    : at;
  const answer = messages
    .slice(first, at + 1)
    .find((m) => m.role === "assistant" && keepsAnswer(m));
  const prompt = messages
    .slice(0, first)
    .findLast((m) => m.role !== "compaction");
  // A plain send's prompt still has the id this client gave it.
  if (!answer && prompt && !isLiveId(prompt.id)) return false;
  const marked = answer ?? prompt;
  if (marked) {
    marked.blocked = true;
    marked.blockedDetail = detail;
    onMarked?.(marked.id);
  }
  return true;
}
