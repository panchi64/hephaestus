import {
  createEffect,
  createMemo,
  createSignal,
  type Accessor,
} from "solid-js";
import { createSettled } from "~/lib/settled";
import { isLive, useChatSession, type Subagent } from "./data";
import type { ChatMessage } from "./model";
import { errorText } from "~/ui";
import { createChatStream } from "./stream/chatStream";
import { resumeOnReturn } from "./stream/resumeOnReturn";

export interface SubagentTranscript {
  /** The transcript, or undefined until the first read lands. */
  messages: Accessor<ChatMessage[] | undefined>;
  failed: Accessor<boolean>;
  /** Why, in the backend's words. */
  failure: Accessor<string | undefined>;
  /** Read it again after a failure: nothing else does while the agent sits waiting. */
  retry: () => void;
  loading: Accessor<boolean>;
  /** The agent's own thread: what it asks, what is queued for it, and sending to it. */
  stream: ReturnType<typeof createChatStream>;
}

/** Catch up when the agent ends: a turn that came and went between two reads of the roster
 *  left no run to attach to. Call inside a reactive root. */
export function watchEndings(
  subagent: () => Subagent,
  catchUp: () => void,
): void {
  // A memo, so it acts once per ending: every roster read hands over a new card, and
  // catching up asks for another read.
  const ended = createMemo(() =>
    isLive(subagent()) ? null : subagent().endedAt,
  );
  createEffect(
    ended,
    (at) => {
      if (at) catchUp();
    },
    { defer: true },
  );
}

/** A sub-agent's conversation as it happens: read once (again when its status or run
 *  changes, which is how a later run on it is found, even one woken while still
 *  `running`), with a stream of its own reattached to the run in flight. The backend
 *  persists a turn only when it ends, so the stream is what shows a running turn.
 *  Unmounting aborts the reader and leaves the run going.
 *
 *  The stream is given no level, effort or agent to send, and compare panes alone name a
 *  model, so a message to the agent leaves it on what it was launched with. */
export function useSubagentTranscript(
  subagent: () => Subagent,
  onChanged?: () => void,
): SubagentTranscript {
  // Memos: every roster read hands over a new card, and the thread is read again only when
  // one of these changes.
  const id = createMemo(() => subagent().conversationId);
  const turn = createMemo(() => `${subagent().status}:${subagent().runId}`);
  const [retries, setRetries] = createSignal(0);
  const session = createSettled(
    useChatSession(id, () => `${turn()}:${retries()}`),
  );
  // A read's failure stands until a later one succeeds, so a retry in flight hides it.
  const [retrying, setRetrying] = createSignal(false);
  createEffect(session.landed, () => void setRetrying(false));
  const failed = (): boolean => session.failed() && !retrying();
  const stream = createChatStream(() => session.value()?.messages, id, {
    activeRun: () => session.value()?.activeRun,
    // A message starts a finished agent again, and the roster is not polled while none
    // is live.
    onSendAccepted: () => onChanged?.(),
    onTurnComplete: () => onChanged?.(),
  });
  watchEndings(subagent, () => void stream.catchUp());
  resumeOnReturn(stream);
  return {
    messages: () => (session.value() ? stream.messages : undefined),
    failed,
    failure: () => (failed() ? errorText(session.error()) : undefined),
    retry: () => {
      setRetrying(true);
      setRetries((n) => n + 1);
    },
    loading: () => session.value() === undefined && !failed(),
    stream,
  };
}
