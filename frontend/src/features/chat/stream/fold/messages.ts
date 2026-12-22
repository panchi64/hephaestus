/**
 * The inbox family: messages waiting in the conversation's inbox, and the moment one
 * reaches the model.
 *
 * Everything but the last is inbox bookkeeping and touches no transcript row. Only
 * `message.injected` does, because from there the message is part of the turn.
 */

import type { RunEvent } from "~/lib/stream";
import type { MessageInjected } from "~/lib/stream/events";
import { foldInboxEvent, type InboxItem } from "../../inbox";
import type { ChatMessage } from "../../model";
import { nextId } from "../patch";
import type { FoldContext } from "./types";

/** What the row is made of: the queued item, or the same fields off the event for a
 *  message this client never saw queued. */
type Injected = Pick<InboxItem, "text" | "source" | "sender" | "notice">;

function injectedItem(
  ev: MessageInjected,
  item: InboxItem | undefined,
): Injected | null {
  // A message that opened the turn is its prompt row already.
  if (ev.opens_turn || item?.turn) return null;
  if (item) return item;
  return ev.text
    ? {
        text: ev.text,
        source: ev.source ?? "operator",
        sender: ev.sender ?? null,
        notice: ev.notice ?? null,
      }
    : null;
}

/** The row an injected message becomes; a system one becomes a notice row. */
function injectedRow(item: Injected, ts: string): ChatMessage {
  if (item.source === "system")
    return {
      id: nextId("n"),
      role: "notice",
      content: item.text,
      notice: item.notice ?? undefined,
      createdAt: ts,
    };
  const fromAgent = item.source === "subagent" || item.source === "agent";
  return {
    id: nextId(fromAgent ? "s" : "u"),
    role: fromAgent ? "subagent" : "user",
    content: item.text,
    createdAt: ts,
    author: item.source === "agent" ? (item.sender ?? undefined) : undefined,
    reporter:
      item.source === "subagent" ? (item.sender ?? undefined) : undefined,
  };
}

/** Fold one inbox event; false when the event is not in this family. */
export function foldMessages(ev: RunEvent, c: FoldContext): boolean {
  const { deps, assistantId } = c;
  const { state, setMessages, inbox } = deps;
  switch (ev.type) {
    case "message.queued":
    case "message.edited":
    case "message.held":
    case "message.withdrawn":
    case "inbox.waiting":
      if (inbox) inbox.set(foldInboxEvent(inbox.get(), ev));
      return true;
    case "message.injected": {
      const item = injectedItem(
        ev,
        inbox?.get().items.find((i) => i.id === ev.message_id),
      );
      if (inbox) inbox.set(foldInboxEvent(inbox.get(), ev));
      if (!item) return true;
      const bubble = injectedRow(item, ev.ts);
      // Split the assistant flow around the message, mirroring how the backend
      // persists the steered turn (…assistant segment, user message, next assistant
      // segment…) so the live transcript and a reload agree.
      setMessages((list) => {
        const target = list.find((m) => m.id === assistantId);
        const targetIsFresh =
          target && !target.blocks?.length && !target.content;
        if (targetIsFresh && list[list.length - 1] === target) {
          // A batch of injections at one boundary shares one fresh segment:
          // slot this message before the placeholder a prior injection opened.
          list.splice(list.length - 1, 0, bubble);
        } else {
          if (target) target.streaming = false;
          list.push(bubble);
          const fresh: ChatMessage = {
            id: nextId("a"),
            role: "assistant",
            model: target?.model,
            content: "",
            blocks: [],
            streaming: true,
            runId: state.activeRunId ?? undefined,
            createdAt: new Date().toISOString(),
          };
          list.push(fresh);
          state.foldTarget = fresh.id;
        }
      });
      return true;
    }
    default:
      return false;
  }
}
