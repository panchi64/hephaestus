/**
 * The mutations the fold performs on one assistant message. Each edits the message in place,
 * so it is called inside a store setter's draft updater. Live messages and blocks share one
 * id counter, so none collides with another or with a persisted row.
 */

import { createStore, flush, reconcile } from "solid-js";
import { isAnswered } from "../model";
import type {
  ChatMessage,
  HostCommand,
  HostCommandBlock,
  ToolInvocation,
} from "../model";
import { findToolCall } from "../toolTree";
import type { TranscriptSetter } from "./branching";

let counter = 0;

/** A transcript store with two setters. `setMessages` flushes after every write, so what it
 *  wrote can be read right back. `setMessagesUnflushed` is for an effect callback, where a
 *  flush is not allowed; nothing may read the transcript back in the same callback.
 *
 *  `inOneWrite` renders once for every `setMessages` made inside it. Those see each other's
 *  writes through their drafts; `messages` itself lags until the end. */
export function createTranscript(): {
  messages: ChatMessage[];
  setMessages: TranscriptSetter;
  setMessagesUnflushed: TranscriptSetter;
  inOneWrite: (run: () => void) => void;
} {
  const [messages, setMessagesUnflushed] = createStore<ChatMessage[]>([]);
  let open: ChatMessage[] | null = null;
  const setMessages: TranscriptSetter = (update) => {
    if (open) {
      update(open);
      return;
    }
    setMessagesUnflushed(update);
    flush();
  };
  return {
    messages,
    setMessages,
    setMessagesUnflushed,
    inOneWrite: (run) => {
      if (open) return run();
      setMessages((draft) => {
        open = draft;
        try {
          run();
        } finally {
          open = null;
        }
      });
    },
  };
}

/** Edit one message of a transcript in place, found by id. */
export type PatchById = (id: string, fn: (m: ChatMessage) => void) => void;

/**
 * Bind a `patchById` to one transcript store. It remembers the last hit and checks it
 * first: every streamed token patches by id, and a scan materializes a store proxy per
 * message. A message that moved misses the hint and falls back to the scan. The lookup is
 * made on the draft, the only place an unflushed write shows.
 */
export function createPatchById(setMessages: TranscriptSetter): PatchById {
  let hint = -1;
  return (id, fn) => {
    setMessages((m) => {
      const i =
        hint >= 0 && hint < m.length && m[hint].id === id
          ? hint
          : m.findIndex((each) => each.id === id);
      if (i < 0) return;
      hint = i;
      fn(m[i]);
    });
  };
}

/** Reconcile the transcript to `next` keyed by id, so a message whose id stays keeps
 *  its identity and its rendered row. */
export const reconcileTranscript =
  (next: ChatMessage[]) =>
  (draft: ChatMessage[]): undefined => {
    reconcile(next, "id")(draft);
  };

/** A client-minted id for something the stream produced but the backend hasn't named
 *  yet — a live block, or an assistant bubble a `message.injected` boundary opened. */
export const nextId = (prefix: string) => `${prefix}-live-${++counter}`;
export const isLiveId = (id: string): boolean => id.includes("-live-");

/** The model has sent something, so a request being sent again got through. */
export function answered(m: ChatMessage): void {
  if (m.retrying) m.retrying = false;
}

/** Append a streamed delta onto the trailing block of `kind`, starting a new
 *  block whenever the kind changes. This is what turns the flat delta stream
 *  into an ordered, interleaved sequence — and what gives a turn *multiple*
 *  thinking blocks (each resumption after a tool/text starts a fresh one). */
export function appendDelta(
  m: ChatMessage,
  kind: "thinking" | "text",
  text: string,
): void {
  answered(m);
  const blocks = m.blocks ?? (m.blocks = []);
  const last = blocks[blocks.length - 1];
  if (last && last.kind === kind) last.text += text;
  else blocks.push({ kind, id: nextId(kind), text });
}

/** Take the last `chars` of streamed `kind` text back off the trailing text and
 *  reasoning blocks, dropping a block it empties. */
export function retractDelta(
  m: ChatMessage,
  kind: "thinking" | "text",
  chars: number,
): void {
  const blocks = m.blocks ?? [];
  let left = chars;
  for (let i = blocks.length - 1; i >= 0 && left > 0; i--) {
    const block = blocks[i];
    if (block.kind !== "text" && block.kind !== "thinking") break;
    if (block.kind !== kind) continue;
    const cut = Math.min(left, block.text.length);
    block.text = block.text.slice(0, block.text.length - cut);
    left -= cut;
    if (!block.text) blocks.splice(i, 1);
  }
}

/** The generic tool call for one id — a rail block's, or one nested on a script's card,
 *  since a script's calls report progress and settle by id like any other. */
export function findTool(
  m: ChatMessage,
  toolCallId: string,
): ToolInvocation | undefined {
  return findToolCall(m.blocks, toolCallId);
}

/** Remove the top-level block of a call still in `preparing` — all of them, or one id. */
export function dropPreparing(m: ChatMessage, toolCallId?: string): void {
  const blocks = m.blocks ?? [];
  // Spliced in place: a new array would remount the blocks that stay.
  for (let i = blocks.length - 1; i >= 0; i--) {
    const b = blocks[i];
    if (
      b.kind === "tool" &&
      b.tool.status === "preparing" &&
      (toolCallId === undefined || b.tool.id === toolCallId)
    )
      blocks.splice(i, 1);
  }
}

/** The terminal block for one call, for a frame that must not open one (see `upsertHost`). */
export function findHost(
  m: ChatMessage,
  toolCallId: string,
): HostCommandBlock | undefined {
  return m.blocks?.find(
    (b): b is HostCommandBlock =>
      b.kind === "host_command" && b.command.toolCallId === toolCallId,
  );
}

/** Apply the operator's verdict on one parked call to `m`: a pending terminal starts
 *  running or closes denied, an approval card retires. False when `m` holds neither.
 *  Shared by the optimistic settle and the `approval.decided` fold, which must agree. */
export function settleDecision(
  m: ChatMessage,
  toolCallId: string,
  approved: boolean,
): boolean {
  const host = findHost(m, toolCallId);
  if (host) {
    if (host.command.phase === "pending")
      host.command.phase = approved ? "running" : "denied";
    return true;
  }
  if (
    !m.blocks?.some(
      (b) => b.kind === "approval" && b.approval.toolCallId === toolCallId,
    )
  )
    return false;
  clearPark(m, toolCallId);
  return true;
}

/** Drop the prompt one call parked on — `approval.required` / `question.asked` open it,
 *  the call's own result retires it. A park block is a prompt, not a record (the tool
 *  block is the record), and a replay carries the result but not the click that answered
 *  it. Keyed per call: a turn can park on two and settle them separately. */
export function clearPark(m: ChatMessage, toolCallId: string): void {
  if (!m.blocks) return;
  m.blocks = m.blocks.filter(
    (b) =>
      !(
        (b.kind === "approval" && b.approval.toolCallId === toolCallId) ||
        // An answered question stays as a transcript row. An unanswered one is dropped, so
        // a settled turn never strands a question nobody can answer.
        (b.kind === "question" &&
          b.question.toolCallId === toolCallId &&
          !isAnswered(b.question))
      ),
  );
}

/** Upsert the terminal block for one call. `name` is kept because several tools render as
 *  terminals and a grant is recorded per tool. A new block lands at `at`, else at the end. */
export function upsertHost(
  m: ChatMessage,
  toolCallId: string,
  name: string,
  patch: Partial<HostCommand>,
  at?: number,
): void {
  const existing = findHost(m, toolCallId);
  if (existing) {
    // Only the denial's own `tool.failed` frame, which carries its text, may patch a denied
    // command: a late result must not repaint one that never ran as OK.
    if (existing.command.phase === "denied" && patch.phase !== "denied") return;
    Object.assign(existing.command, patch);
  } else {
    const blocks = m.blocks ?? (m.blocks = []);
    blocks.splice(at ?? blocks.length, 0, {
      kind: "host_command",
      id: `host-${toolCallId}`,
      command: { toolCallId, name, command: "", phase: "pending", ...patch },
    });
  }
}
