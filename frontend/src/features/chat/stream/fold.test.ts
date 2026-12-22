import { describe, expect, spyOn, test } from "bun:test";
import { createStore } from "solid-js";
import {
  CONTEXT_OVERFLOW_AFTER_FOLD_DETAIL,
  CONTEXT_OVERFLOW_DETAIL,
  type ContextWindow,
  type RunEvent,
  type TaskItem,
} from "~/lib/stream";
import type { SpanFields } from "~/lib/stream/events";
import { toast } from "~/ui";
import { ERRORED_DETAIL } from "../data/stopMarker";
import { emptyInbox, type InboxState } from "../inbox";
import { failureOf, rememberFailure } from "../runFailure";
import type { ChatMessage, CompactionProgress } from "../model";
import { FOLD_RUN_KIND, createFolder, type FoldState } from "./fold";
import { createPatchById } from "./patch";

function harness(
  seed: ChatMessage[] = [],
  hooks: {
    onFoldMisplaced?: () => void;
    setUsage?: (usage: ContextWindow | null) => void;
    setTasks?: (items: TaskItem[]) => void;
    onSpan?: (runId: string, span: SpanFields) => void;
  } = {},
) {
  const [messages, setMessages] = createStore<ChatMessage[]>(seed);
  let inbox: InboxState = emptyInbox;
  const state: FoldState = {
    maxFoldedSeq: 0,
    foldTarget: null,
    tasksRevision: 0,
    planRevision: 0,
    activeRunId: "run-1",
    runKind: null,
    epoch: 0,
    replayThrough: 0,
  };
  const fold = createFolder({
    state,
    patchById: createPatchById(messages, setMessages),
    setMessages,
    inbox: {
      get: () => inbox,
      set: (next) => {
        inbox = next;
      },
    },
    setSnapshots: () => {},
    setTasks: hooks.setTasks ?? (() => {}),
    setPlan: () => {},
    setPermission: () => {},
    setUsage: hooks.setUsage ?? (() => {}),
    setStats: () => {},
    setErrored: () => {},
    setTitlePending: () => {},
    onFoldMisplaced: hooks.onFoldMisplaced,
    onSpan: hooks.onSpan,
  });
  return {
    fold: (ev: RunEvent) => fold("a1", ev),
    /** An event stamped by the drive that owns `epoch`, as the drive stamps its own. */
    foldFrom: (ev: RunEvent, epoch: number) => fold("a1", ev, epoch),
    state,
    messages,
    inbox: () => inbox,
  };
}

const turn = (): ChatMessage[] => [
  { id: "u1", role: "user", content: "go on", createdAt: "" },
  { id: "a1", role: "assistant", content: "", blocks: [], createdAt: "" },
];

let seq = 0;
const started = (
  reason: "threshold" | "overflow" | "manual",
  messages = 12,
): RunEvent => ({
  type: "compaction.started",
  seq: ++seq,
  ts: "",
  conversation_id: "c1",
  reason,
  messages,
  tokens_estimate: 40_000,
});

const compacted = (
  id: string,
  reason?: "threshold" | "overflow" | "manual",
): RunEvent => ({
  type: "conversation.compacted",
  seq: ++seq,
  ts: "",
  conversation_id: "c1",
  message_id: id,
  summary: "what happened so far",
  messages_compacted: 12,
  tokens_before: 40_000,
  tokens_after: 3_000,
  after_message_id: "u1",
  reason,
});

/** Every fold still in flight, in order — a compaction turn that has live state on it. */
function live(messages: ChatMessage[]): CompactionProgress[] {
  return messages
    .filter((m) => m.role === "compaction" && m.compaction)
    .map((m) => m.compaction!);
}

const delta = (text: string, restart = false): RunEvent =>
  ({
    type: "compaction.delta",
    seq: ++seq,
    ts: "",
    conversation_id: "c1",
    text,
    restart,
  }) as RunEvent;

describe("a fold in flight is a turn in the transcript", () => {
  test("the turn opens unfinished, carrying what is going into the fold", () => {
    const h = harness(turn());
    h.fold(started("threshold"));
    expect(live(h.messages)).toEqual([
      { reason: "threshold", messages: 12, tokensEstimate: 40_000 },
    ]);
  });

  test("it opens even with no assistant turn to hang off", () => {
    // A hand-started fold runs between turns, with no assistant message in flight.
    const h = harness([]);
    h.fold(started("manual"));
    expect(live(h.messages).map((c) => c.reason)).toEqual(["manual"]);
  });

  test("the summary streams into the live turn as it is written", () => {
    const h = harness(turn());
    h.fold(started("threshold"));
    h.fold(delta("what "));
    h.fold(delta("happened"));
    expect(live(h.messages)[0].summary).toBe("what happened");
  });

  test("a summarizer that starts over drops what it streamed first", () => {
    const h = harness(turn());
    h.fold(started("threshold"));
    h.fold(delta("Let me look at the file first"));
    h.fold(delta("", true));
    h.fold(delta("what happened"));
    expect(live(h.messages)[0].summary).toBe("what happened");
  });

  test("the summary landing replaces the live turn with the settled one", () => {
    // The live text is the model's raw, unfenced working; keeping both would leave it
    // on screen beside the settled summary.
    const h = harness(turn());
    h.fold(started("threshold"));
    h.fold(delta("draft"));
    h.fold(compacted("chk-1", "threshold"));
    expect(live(h.messages)).toHaveLength(0);
    expect(h.messages.find((m) => m.id === "chk-1")?.role).toBe("compaction");
  });

  test("two folds in one turn are two pauses, one at a time", () => {
    // The prelude can fold at the threshold, then the same turn folds again when the
    // provider still refuses the request. Only one is ever live.
    const h = harness(turn());
    h.fold(started("threshold"));
    h.fold(compacted("chk-1", "threshold"));
    h.fold(started("overflow", 4));
    expect(live(h.messages).map((c) => c.reason)).toEqual(["overflow"]);
    expect(h.messages.filter((m) => m.role === "compaction")).toHaveLength(2);
  });

  test("a replayed frame does not open a second turn", () => {
    // A reattach replays the buffer from seq 0; the seq high-water mark drops the overlap.
    const h = harness(turn());
    const ev = started("threshold");
    h.fold(ev);
    h.fold(ev);
    expect(live(h.messages)).toHaveLength(1);
  });
});

describe("the divider records why the fold happened", () => {
  test("the reason rides from the event onto the stored message", () => {
    const h = harness(turn());
    h.fold(compacted("chk-1", "overflow"));
    const divider = h.messages.find((m) => m.id === "chk-1");
    expect(divider?.role).toBe("compaction");
    expect(divider?.compactionReason).toBe("overflow");
  });

  test("a backend that sends no reason reads as the ordinary fold", () => {
    // Optional on the wire only so an older backend still renders; such a backend has no
    // overflow retry, so threshold is the only thing it could mean.
    const h = harness(turn());
    h.fold(compacted("chk-1"));
    expect(h.messages.find((m) => m.id === "chk-1")?.compactionReason).toBe(
      "threshold",
    );
  });

  test("the divider is seated after the turn the backend named", () => {
    const h = harness(turn());
    h.fold(compacted("chk-1", "manual"));
    expect(h.messages.map((m) => m.id)).toEqual(["u1", "chk-1", "a1"]);
  });
});

test("the blocked detail the retry control keys on is the backend's exact string", () => {
  // `BlockedFooter` offers "Compact and retry" on an equality test against this; drift
  // makes the control silently vanish.
  expect(CONTEXT_OVERFLOW_DETAIL).toBe("context window exceeded");
});

describe("the context stop's toast", () => {
  // Two context stops: one "Compact and retry" can answer, and one it cannot (the fold
  // it would run just failed). The notice carries the blocked turn's marker so toast and
  // button agree.
  const notice = (detail: string): RunEvent => ({
    type: "limit.notice",
    seq: ++seq,
    ts: "",
    limit: "context",
    message: "This conversation reached the model's context window.",
    detail,
  });

  test("names the control on a turn that has not folded yet", () => {
    const spy = spyOn(toast, "error");
    harness(turn()).fold(notice(CONTEXT_OVERFLOW_DETAIL));
    expect(spy.mock.calls.at(-1)?.[0]).toContain("Compact and retry");
    spy.mockRestore();
  });

  test("withholds it once the turn has already folded and overran anyway", () => {
    const spy = spyOn(toast, "error");
    harness(turn()).fold(notice(CONTEXT_OVERFLOW_AFTER_FOLD_DETAIL));
    expect(spy.mock.calls.at(-1)?.[0]).not.toContain("Compact and retry");
    spy.mockRestore();
  });
});

test("the after-fold blocked detail is the backend's exact string", () => {
  // `BlockedFooter` tests equality against the other constant, so this must stay
  // distinct or a turn that already folded offers to fold again.
  expect(CONTEXT_OVERFLOW_AFTER_FOLD_DETAIL).toBe(
    "context window exceeded after compaction",
  );
  expect(CONTEXT_OVERFLOW_AFTER_FOLD_DETAIL).not.toBe(CONTEXT_OVERFLOW_DETAIL);
});

describe("why Auto asked", () => {
  const asked = (
    name: string,
    autoReason: string | null,
    command?: string,
  ): RunEvent => ({
    type: "approval.required",
    seq: ++seq,
    ts: "",
    tool_call_id: "t1",
    name,
    args: command ? { command } : {},
    summary: `Runs ${name}`,
    explanation: null,
    auto_reason: autoReason,
  });

  const blockOf = (messages: ChatMessage[], kind: string) =>
    messages.find((m) => m.id === "a1")?.blocks?.find((b) => b.kind === kind);

  test("the reason rides onto the card that asks", () => {
    const h = harness(turn());
    h.fold(asked("mail_send", "it acts outside the VM"));
    const block = blockOf(h.messages, "approval");
    expect(block?.kind === "approval" && block.approval.autoReason).toBe(
      "it acts outside the VM",
    );
  });

  test("and onto the terminal, which is where the shell asks", () => {
    const h = harness(turn());
    h.fold(asked("shell_run_on_host", "it runs on the host", "brew install x"));
    const block = blockOf(h.messages, "host_command");
    expect(block?.kind === "host_command" && block.command.autoReason).toBe(
      "it runs on the host",
    );
  });

  test("an approval at another level carries none", () => {
    const h = harness(turn());
    h.fold(asked("mail_send", null));
    const block = blockOf(h.messages, "approval");
    expect(
      block?.kind === "approval" && block.approval.autoReason,
    ).toBeUndefined();
  });

  test("a review frame from an older backend is dropped", () => {
    const h = harness(turn());
    h.fold({
      type: "review.started",
      seq: ++seq,
      ts: "",
      tool_call_id: "t1",
    } as unknown as RunEvent);
    expect(h.messages.find((m) => m.id === "a1")?.blocks ?? []).toEqual([]);
  });
});

/**
 * Operator messages and sub-agent reports share the queue, but a report must not render
 * as the operator's (wrong attribution, edit/withdraw affordances) and must match what
 * the backend labels after a reload.
 */
describe("whose queued message it is", () => {
  const queued = (
    text: string,
    source?: "operator" | "subagent" | "agent" | "system",
  ): RunEvent => ({
    type: "message.queued",
    seq: ++seq,
    ts: "",
    message_id: "q1",
    text,
    ...(source === undefined ? {} : { source }),
  });
  const fromAgent = (
    text: string,
    sender: string,
    source: "subagent" | "agent" = "agent",
  ): RunEvent => ({
    type: "message.queued",
    seq: ++seq,
    ts: "",
    message_id: "q1",
    text,
    source,
    sender,
  });
  const injected = (source?: "operator" | "subagent" | "agent"): RunEvent => ({
    type: "message.injected",
    seq: ++seq,
    ts: "",
    message_id: "q1",
    ...(source === undefined ? {} : { source }),
  });

  const rows = (h: ReturnType<typeof harness>) =>
    h.messages.filter((m) => m.id !== "u1" && m.role !== "assistant");

  test("an unmarked frame is the operator's, as it always was", () => {
    // An older backend sends no `source`; everything it queued was the operator's.
    const h = harness(turn());
    h.fold(queued("actually, check the tests too"));
    expect(h.inbox().items[0]?.source).toBe("operator");
    h.fold(injected());
    expect(rows(h)[0]?.role).toBe("user");
  });

  test("a queued message waits in the inbox, not in the transcript", () => {
    const h = harness(turn());
    h.fold(queued("explorer: the parser is in lexer.ts", "subagent"));
    expect(h.inbox().items).toHaveLength(1);
    expect(rows(h)).toHaveLength(0);
  });

  test("another agent's message lands as a subagent row carrying its sender", () => {
    const h = harness(turn());
    h.fold(fromAgent("check the lexer", "planner"));
    h.fold(injected("agent"));
    const row = rows(h)[0];
    expect(row?.role).toBe("subagent");
    expect(row?.author).toBe("planner");
    expect(row?.reporter).toBeUndefined();
    expect(h.inbox().items).toHaveLength(0);
  });

  test("a report carries who reported, and is not mistaken for a message", () => {
    const h = harness(turn());
    h.fold(fromAgent("`fixer`: done.", "fixer", "subagent"));
    h.fold(injected("subagent"));
    const row = rows(h)[0];
    expect(row?.role).toBe("subagent");
    expect(row?.reporter).toBe("fixer");
    expect(row?.author).toBeUndefined();
  });

  test("a turn item opens its own turn, so injecting it adds no row here", () => {
    const h = harness(turn());
    h.fold({ ...queued("with a file"), turn: true } as RunEvent);
    expect(h.inbox().items[0]?.turn).toBe(true);
    h.fold(injected());
    expect(h.inbox().items).toHaveLength(0);
    expect(rows(h)).toHaveLength(0);
  });

  test("a report this client never saw queued is drawn from the event alone", () => {
    const h = harness(turn());
    const report = {
      ...injected("subagent"),
      text: "`fixer`: done.",
      sender: "fixer",
    } as RunEvent;
    h.fold(report);
    expect(rows(h)[0]).toMatchObject({
      role: "subagent",
      reporter: "fixer",
      content: "`fixer`: done.",
    });
  });

  test("one that opened the turn is not drawn twice", () => {
    const h = harness(turn());
    h.fold({
      ...injected("subagent"),
      text: "`fixer`: done.",
      opens_turn: true,
    } as RunEvent);
    expect(rows(h)).toHaveLength(0);
  });

  test("a withdrawn message leaves the inbox and never reaches the transcript", () => {
    const h = harness(turn());
    h.fold(queued("never mind"));
    h.fold({
      type: "message.withdrawn",
      seq: ++seq,
      ts: "",
      message_id: "q1",
    });
    expect(h.inbox().items).toHaveLength(0);
    expect(rows(h)).toHaveLength(0);
  });

  test("inbox.waiting is folded as the Stop hold", () => {
    const h = harness(turn());
    h.fold({ type: "inbox.waiting", seq: ++seq, ts: "", waiting: true });
    expect(h.inbox().waiting).toBe(true);
    h.fold({ type: "inbox.waiting", seq: ++seq, ts: "", waiting: false });
    expect(h.inbox().waiting).toBe(false);
  });
});

describe("a fold that declines still says why", () => {
  // A fold with nothing to summarize emits no `compaction.started`, so there is no live
  // turn to clean up; the report must not be keyed on that cleanup.
  const ended = (detail: string): RunEvent =>
    ({
      type: "run.ended",
      seq: ++seq,
      ts: "",
      outcome: "blocked",
      detail,
    }) as RunEvent;

  const startedRun = (kind: string): RunEvent =>
    ({
      type: "run.started",
      seq: ++seq,
      ts: "",
      run_id: "r1",
      kind,
    }) as RunEvent;

  test("a blocked fold reports the backend's sentence", () => {
    const spy = spyOn(toast, "info");
    const h = harness(turn());
    h.fold(startedRun("compaction"));
    h.fold(ended("Nothing to fold yet."));
    expect(spy).toHaveBeenCalledWith("Nothing to fold yet.");
    spy.mockRestore();
  });

  test("a blocked chat turn does not — it already marks the turn it stopped", () => {
    // The turn's persistent "Stopped:" marker already carries the detail.
    const spy = spyOn(toast, "info");
    const h = harness(turn());
    h.fold(startedRun("chat"));
    h.fold(ended("The context window is full."));
    expect(spy).not.toHaveBeenCalled();
    spy.mockRestore();
  });

  test("the kind is spent at the terminal, so the next run does not inherit it", () => {
    // A transport-resume drive never sees `run.started`; a stale kind would report a
    // chat turn's stop.
    const spy = spyOn(toast, "info");
    const h = harness(turn());
    h.fold(startedRun(FOLD_RUN_KIND));
    h.fold(ended("Nothing to fold yet."));
    h.fold(ended("The context window is full."));
    expect(spy).toHaveBeenCalledTimes(1);
    spy.mockRestore();
  });
});

describe("an event belongs to the drive that read it", () => {
  const tasks = (): RunEvent =>
    ({
      type: "tasks.updated",
      seq: ++seq,
      ts: "",
      items: [{ content: "write it", status: "pending" }],
    }) as unknown as RunEvent;
  const queued = (): RunEvent =>
    ({
      type: "message.queued",
      seq: ++seq,
      ts: "",
      message_id: "q1",
      text: "and then?",
      source: "operator",
    }) as unknown as RunEvent;

  test("a frame from a superseded drive writes nothing into the thread now bound", () => {
    // A chunk read before a thread switch but delivered after would write the old
    // thread's state into the new one.
    const seen: TaskItem[][] = [];
    const h = harness(turn(), { setTasks: (items) => seen.push(items) });
    h.state.epoch = 2; // the switch superseded drive 1; drive 2 now owns the fold
    h.foldFrom(tasks(), 1);
    h.foldFrom(queued(), 1);
    expect(seen).toEqual([]);
    expect(h.inbox().items).toHaveLength(0);
    expect(h.state.maxFoldedSeq).toBe(0);
  });

  test("the current drive's frames fold as normal", () => {
    const seen: TaskItem[][] = [];
    const h = harness(turn(), { setTasks: (items) => seen.push(items) });
    h.state.epoch = 2;
    h.foldFrom(tasks(), 2);
    expect(seen).toHaveLength(1);
  });
});

describe("a replay folds into state but announces nothing", () => {
  const runError = (): RunEvent =>
    ({
      type: "run.error",
      seq: ++seq,
      ts: "",
      message: "the model fell over",
      kind: null,
    }) as RunEvent;
  const limit = (): RunEvent =>
    ({
      type: "limit.notice",
      seq: ++seq,
      ts: "",
      limit: "steps",
      message: "Step limit reached.",
      detail: null,
    }) as unknown as RunEvent;

  test("a replayed failure toasts nothing, and the turn still stops", () => {
    const err = spyOn(toast, "error");
    const h = harness([
      ...turn().slice(0, 1),
      { ...turn()[1], streaming: true },
    ]);
    h.state.replayThrough = 10_000;
    h.fold(runError());
    expect(err).not.toHaveBeenCalled();
    expect(h.messages[1].streaming).toBe(false);
    err.mockRestore();
  });

  test("the same failure toasts when it is live", () => {
    const err = spyOn(toast, "error");
    harness(turn()).fold(runError());
    expect(err).toHaveBeenCalledWith(
      "Something went wrong and this turn stopped. the model fell over",
    );
    err.mockRestore();
  });

  test("a compaction that dies leaves an older failed turn its own cause", () => {
    const err = spyOn(toast, "error").mockReturnValue(0);
    const h = harness([
      ...turn().slice(0, 1),
      {
        id: "old",
        role: "assistant",
        content: "",
        blocks: [{ kind: "text", id: "t", text: "half" }],
        blocked: true,
        blockedDetail: ERRORED_DETAIL,
        createdAt: "",
      },
    ]);
    const cause = { kind: "ModelRateLimitError", message: "429" };
    rememberFailure("old", cause);
    h.state.runKind = FOLD_RUN_KIND;
    h.fold(runError());
    expect(failureOf("old")).toEqual(cause);
    err.mockRestore();
  });

  test("a failed request reads as retrying until the model answers it", () => {
    const info = spyOn(toast, "info").mockReturnValue(0);
    const h = harness(turn());
    const event = (seq: number, body: object) =>
      ({ seq, ts: "", ...body }) as unknown as RunEvent;
    h.fold(
      event(20_001, {
        type: "limit.notice",
        limit: "continue",
        message: "The model connection failed; retrying in 2s (1 of 2)",
      }),
    );
    expect(h.messages[1].retrying).toBe(true);
    expect(info).toHaveBeenCalledWith(
      "The model connection failed; retrying in 2s (1 of 2)",
    );
    h.fold(event(20_002, { type: "step.started", index: 2, title: null }));
    expect(h.messages[1].retrying).toBe(true);
    h.fold(event(20_003, { type: "answer.delta", text: "So" }));
    expect(h.messages[1].retrying).toBe(false);
    info.mockRestore();
  });

  test("a replayed limit says nothing", () => {
    const err = spyOn(toast, "error");
    const h = harness(turn());
    h.state.replayThrough = 10_000;
    h.fold(limit());
    expect(err).not.toHaveBeenCalled();
    err.mockRestore();
  });

  test("a replayed fold seats its checkpoint without the toast", () => {
    const info = spyOn(toast, "info");
    const h = harness(turn());
    h.state.replayThrough = 10_000;
    h.fold(compacted("chk-1", "threshold"));
    expect(h.messages.map((m) => m.id)).toEqual(["u1", "chk-1", "a1"]);
    expect(info).not.toHaveBeenCalled();
    info.mockRestore();
  });

  test("the boundary is the attach point: events past it are live", () => {
    const err = spyOn(toast, "error");
    const h = harness(turn());
    const past = runError();
    h.state.replayThrough = past.seq - 1;
    h.fold(past);
    expect(err).toHaveBeenCalledTimes(1);
    err.mockRestore();
  });
});

describe("a fold that did not land", () => {
  const failed = (reason: "threshold" | "overflow" | "manual"): RunEvent =>
    ({
      type: "compaction.failed",
      seq: ++seq,
      ts: "",
      reason,
      message: "The summarizer wrote nothing.",
    }) as RunEvent;

  test("takes the in-progress fold turn back out and says why", () => {
    const err = spyOn(toast, "error");
    const h = harness(turn());
    h.fold(started("manual"));
    h.fold(delta("half a sum"));
    expect(live(h.messages)).toHaveLength(1);
    h.fold(failed("manual"));
    expect(live(h.messages)).toHaveLength(0);
    expect(h.messages.map((m) => m.id)).toEqual(["u1", "a1"]);
    expect(err).toHaveBeenCalledWith("The summarizer wrote nothing.");
    err.mockRestore();
  });

  test("a replayed failure removes the turn but does not toast", () => {
    const err = spyOn(toast, "error");
    const h = harness(turn());
    h.state.replayThrough = 10_000;
    h.fold(started("threshold"));
    h.fold(failed("threshold"));
    expect(live(h.messages)).toHaveLength(0);
    expect(err).not.toHaveBeenCalled();
    err.mockRestore();
  });
});

describe("a checkpoint whose boundary this transcript does not hold", () => {
  const orphan = (id: string): RunEvent =>
    ({
      ...(compacted(id, "threshold") as object),
      after_message_id: "not-here",
    }) as RunEvent;

  test("is not appended at the bottom — the thread is re-read instead", () => {
    let rereads = 0;
    const h = harness(turn(), { onFoldMisplaced: () => (rereads += 1) });
    h.fold(orphan("chk-1"));
    expect(h.messages.map((m) => m.id)).toEqual(["u1", "a1"]);
    expect(rereads).toBe(1);
  });

  test("asks once per checkpoint, so a backend that keeps naming it cannot loop", () => {
    let rereads = 0;
    const h = harness(turn(), { onFoldMisplaced: () => (rereads += 1) });
    h.fold(orphan("chk-1"));
    h.fold(orphan("chk-1"));
    expect(rereads).toBe(1);
  });

  test("a null boundary is the backend's own word that the checkpoint goes last", () => {
    const h = harness(turn());
    h.fold({
      ...(compacted("chk-1", "threshold") as object),
      after_message_id: null,
    } as RunEvent);
    expect(h.messages.map((m) => m.id)).toEqual(["u1", "a1", "chk-1"]);
  });
});

describe("the context meter", () => {
  const metrics = (context?: ContextWindow | null): RunEvent =>
    ({
      type: "run.metrics",
      seq: ++seq,
      ts: "",
      steps: 0,
      tool_calls: 0,
      turns: 0,
      ...(context === undefined ? {} : { context }),
    }) as unknown as RunEvent;
  const window: ContextWindow = {
    used: 10,
    window: 100,
    fraction: 0.1,
    level: "nominal",
    parts: null,
  };

  test("an explicit null clears it — the model has no window", () => {
    const seen: (ContextWindow | null)[] = [];
    harness(turn(), { setUsage: (u) => seen.push(u) }).fold(metrics(null));
    expect(seen).toEqual([null]);
  });

  test("a frame that carries no context at all leaves it where it was", () => {
    const seen: (ContextWindow | null)[] = [];
    harness(turn(), { setUsage: (u) => seen.push(u) }).fold(metrics());
    expect(seen).toEqual([]);
  });

  test("a reading replaces it", () => {
    const seen: (ContextWindow | null)[] = [];
    harness(turn(), { setUsage: (u) => seen.push(u) }).fold(metrics(window));
    expect(seen).toEqual([window]);
  });
});

describe("a parked approval's cautions and replay", () => {
  const asked = (name: string, extra: Record<string, unknown> = {}): RunEvent =>
    ({
      type: "approval.required",
      seq: ++seq,
      ts: "",
      tool_call_id: "t1",
      name,
      args: name === "shell_run_command" ? { command: "ls" } : {},
      summary: `Runs ${name}`,
      explanation: null,
      ...extra,
    }) as RunEvent;

  const blocks = (messages: ChatMessage[], kind: string) =>
    messages.find((m) => m.id === "a1")?.blocks?.filter((b) => b.kind === kind);

  test("the once-only reason and the level's reason land on the approval card", () => {
    const h = harness(turn());
    h.fold(
      asked("mail_send", {
        guard: "sends mail",
        auto_reason: "it acts on your mail server",
      }),
    );
    const block = blocks(h.messages, "approval")?.[0];
    expect(block?.kind === "approval" && block.approval.guard).toBe(
      "sends mail",
    );
    expect(block?.kind === "approval" && block.approval.autoReason).toBe(
      "it acts on your mail server",
    );
  });

  test("a guard the backend copied into the explanation is not printed twice", () => {
    const h = harness(turn());
    h.fold(
      asked("mail_send", { guard: "sends mail", explanation: "sends mail" }),
    );
    const block = blocks(h.messages, "approval")?.[0];
    expect(
      block?.kind === "approval" && block.approval.explanation,
    ).toBeUndefined();
  });

  test("and on the terminal, where the shell asks", () => {
    const h = harness(turn());
    h.fold(asked("shell_run_command", { guard: "g" }));
    const block = blocks(h.messages, "host_command")?.[0];
    expect(block?.kind === "host_command" && block.command.guard).toBe("g");
  });

  test("a replayed approval shows one card for the call", () => {
    const h = harness(turn());
    h.fold(asked("mail_send"));
    h.fold(asked("mail_send"));
    expect(blocks(h.messages, "approval")).toHaveLength(1);
  });

  test("a replayed terminal approval still shows one block", () => {
    const h = harness(turn());
    h.fold(asked("shell_run_command"));
    h.fold(asked("shell_run_command"));
    expect(blocks(h.messages, "host_command")).toHaveLength(1);
  });

  test("two different calls keep two cards", () => {
    const h = harness(turn());
    h.fold(asked("mail_send"));
    h.fold(asked("mail_send", { tool_call_id: "t2" }));
    expect(blocks(h.messages, "approval")).toHaveLength(2);
  });

  const decided = (approved: boolean, toolCallId = "t1"): RunEvent => ({
    type: "approval.decided",
    seq: ++seq,
    ts: "",
    tool_call_id: toolCallId,
    approved,
  });

  test("a replay of a decided call that is still running reopens no card", () => {
    const h = harness(turn());
    h.fold(asked("mail_send"));
    h.fold(asked("mail_send", { tool_call_id: "t2" }));
    h.fold(decided(true));
    const left = blocks(h.messages, "approval") ?? [];
    expect(
      left.map((b) => b.kind === "approval" && b.approval.toolCallId),
    ).toEqual(["t2"]);
  });

  const started = (name: string, toolCallId = "t1"): RunEvent => ({
    type: "tool.started",
    seq: ++seq,
    ts: "",
    tool_call_id: toolCallId,
    name,
    args: { command: "ls" },
  });

  const phaseOf = (messages: ChatMessage[]) => {
    const block = blocks(messages, "host_command")?.[0];
    return block?.kind === "host_command" ? block.command.phase : undefined;
  };

  test("a terminal a grant already cleared runs without asking", () => {
    const h = harness(turn());
    h.fold(started("shell_run_command"));
    expect(phaseOf(h.messages)).toBe("running");
  });

  test("a terminal that needs the operator waits on them", () => {
    const h = harness(turn());
    h.fold(started("shell_run_command"));
    h.fold(asked("shell_run_command"));
    expect(phaseOf(h.messages)).toBe("pending");
  });

  test("a decided terminal leaves pending for the operator's verdict", () => {
    const h = harness(turn());
    h.fold(asked("shell_run_command"));
    h.fold(decided(false));
    const block = blocks(h.messages, "host_command")?.[0];
    expect(block?.kind === "host_command" && block.command.phase).toBe(
      "denied",
    );
  });

  const deniedFrame = (name: string): RunEvent => ({
    type: "tool.failed",
    seq: ++seq,
    ts: "",
    tool_call_id: "t1",
    name,
    error: "error[denied]: ls was not run and the operator was not asked",
    denied: true,
  });

  test("a shell command the level refused reads as denied, not as its output", () => {
    const h = harness(turn());
    h.fold(started("shell_run_command"));
    h.fold(deniedFrame("shell_run_command"));
    const block = blocks(h.messages, "host_command")?.[0];
    expect(block?.kind === "host_command" && block.command).toMatchObject({
      phase: "denied",
      error: "error[denied]: ls was not run and the operator was not asked",
    });
    expect(block?.kind === "host_command" && block.command.stdout).toBe(
      undefined,
    );
  });

  test("any other denied call is marked denied on its card", () => {
    const h = harness(turn());
    h.fold(started("mail_send"));
    h.fold(deniedFrame("mail_send"));
    const block = blocks(h.messages, "tool")?.[0];
    expect(block?.kind === "tool" && block.tool).toMatchObject({
      status: "error",
      denied: true,
    });
  });

  test("a call sent back for revision is marked revised on its card", () => {
    const h = harness(turn());
    h.fold(started("plan_submit"));
    h.fold({ ...deniedFrame("plan_submit"), revised: true } as RunEvent);
    const block = blocks(h.messages, "tool")?.[0];
    expect(block?.kind === "tool" && block.tool).toMatchObject({
      status: "error",
      denied: true,
      revised: true,
    });
  });

  test("an ordinary failure is not marked denied", () => {
    const h = harness(turn());
    h.fold(started("mail_send"));
    h.fold({ ...deniedFrame("mail_send"), denied: undefined } as RunEvent);
    const block = blocks(h.messages, "tool")?.[0];
    expect(block?.kind === "tool" && block.tool.denied).toBe(undefined);
  });
});

describe("the turn-limit notice", () => {
  test("is announced like the other stops", () => {
    const spy = spyOn(toast, "error");
    harness(turn()).fold({
      type: "limit.notice",
      seq: ++seq,
      ts: "",
      limit: "turn_limit",
      message: "This agent reached its request cap.",
    });
    expect(spy.mock.calls.at(-1)?.[0]).toBe(
      "This agent reached its request cap.",
    );
    spy.mockRestore();
  });
});

describe("span.completed", () => {
  test("hands the span to the trace view under the streaming run, not the transcript", () => {
    const seen: [string, string][] = [];
    const h = harness(turn(), {
      onSpan: (runId, span) => seen.push([runId, span.span_id]),
    });
    h.fold({
      type: "span.completed",
      seq: ++seq,
      ts: "",
      span_id: "s1",
      trace_id: "t1",
      parent_span_id: null,
      kind: "model",
      agent_name: "main",
      model: "m",
      tool_name: null,
      started_at: "2026-11-02T12:00:00Z",
      duration_ms: 1200,
      ttft_ms: 300,
      input_tokens: 10,
      output_tokens: 5,
      cache_read_tokens: null,
      cache_write_tokens: null,
      cost_usd: 0.001,
      error_type: null,
    });
    expect(seen).toEqual([["run-1", "s1"]]);
    expect(h.messages[1]!.blocks).toEqual([]);
  });
});
