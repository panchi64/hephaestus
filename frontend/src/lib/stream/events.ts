/**
 * The run event protocol: the client mirror of `backend/runs/events/` (v1). Every frame
 * on a run's SSE stream is a flat envelope `{ type, seq, ts, ...payload }`. Keep it in
 * lockstep with the backend union.
 */

export const PROTOCOL_VERSION = 1;

interface Base {
  seq: number;
  ts: string;
}

/** The run is waiting for its model endpoint to have room; re-sent whenever any of this
 *  changes. `position` counts from 1. `run.started` ends the wait, or `run.dequeued` for a
 *  run that had already started and stepped aside. */
export interface RunQueued extends Base {
  type: "run.queued";
  position: number;
  endpoint: string;
  /** Unattended work holds a place it can be asked to give up. */
  can_pause: boolean;
}
export interface RunDequeued extends Base {
  type: "run.dequeued";
}
export interface RunStarted extends Base {
  type: "run.started";
  run_id: string;
  kind: string;
  protocol_version: number;
}
/** The occupied window, split three ways and scaled to sum to `ContextWindow.used`.
 *  No provider reports a breakdown, so these are estimates; render them with a `~`. */
export interface ContextComposition {
  /** The standing brief: instructions + system prompt. */
  system: number;
  /** Every tool name, description and JSON schema handed to the model. */
  tools: number;
  messages: number;
  /** The totals itemised; a group's segments sum to its total. Empty when only the totals
   *  were measured. */
  segments: ContextSegment[];
}

/** The backend emits no zero rows and no fixed roster; never expect a particular id. */
export interface ContextSegment {
  /** A backend slug: a tool category, an instruction provider, or a message class. The
   *  wording is the client's. */
  id: string;
  group: "brief" | "tools" | "messages";
  tokens: number;
  /** The population behind the figure (tools in a category); null where it is not
   *  measured. */
  count: number | null;
}

/** Derived by the backend and only rendered here. Null on a metrics frame when unmeasurable
 *  (no window or no token usage). */
export interface ContextWindow {
  /** Prompt + generation tokens. */
  used: number;
  window: number;
  /** 0–1. */
  fraction: number;
  level: "nominal" | "warn" | "alert";
  /** Null when unmeasured (no turn measured since the process started), never zeroed. */
  parts: ContextComposition | null;
  /** This thread's fold point, override applied; never substitute the settings value.
   *  Null means no policy reported; folding switched off is `active: false`. */
  fold?: FoldPoint | null;
}

/** Mirrors `FoldPoint` in `backend/runs/events/`. */
export interface FoldPoint {
  /** The share of the window at which the fold fires, 0–1. */
  fraction: number;
  active: boolean;
}

/** The latest model request alone; the rest of `RunMetrics` is cumulative.
 *  A null field means the provider reported nothing, never zero. */
export interface LastRequestUsage {
  /** The model that actually answered, prefixed by its provider when one is reported
   *  (`openai:qwen3-32b`). Not necessarily the model the thread is bound to. */
  route: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_tokens: number | null;
  cache_write_tokens: number | null;
  /** Null when the model has no published price. */
  cost_usd: number | null;
  /** Anthropic cache diagnostics: where the prompt diverged from the previous request's. */
  cache_miss_reason: string | null;
  cache_missed_tokens: number | null;
}

/** Cumulative over the conversation, not the run, and derived server-side.
 *  Null means unmeasured, never 0 (see `RunMetrics` in `backend/runs/events/`). */
export interface RunMetrics extends Base {
  type: "run.metrics";
  steps: number;
  tool_calls: number;
  /** Completed operator exchanges, where `steps` counts the model round-trips. */
  turns: number;
  input_tokens: number | null;
  output_tokens: number | null;
  /** Provider-reported cached prompt tokens; null when the endpoint reports none. */
  cache_read_tokens: number | null;
  cache_write_tokens: number | null;
  /** Dollars over the priced responses, and what caching saved; null when unpriced. */
  cost_usd: number | null;
  saved_usd: number | null;
  /** Backend wall-clock; `llm_ms` includes connect and queue time. */
  llm_ms: number | null;
  tool_ms: number | null;
  ttft_ms_total: number | null;
  ttft_samples: number;
  /** Cached share of prompt tokens (0–1), mean time to first content, and generation
   *  throughput against model time. */
  cache_hit_ratio: number | null;
  ttft_avg_ms: number | null;
  output_tokens_per_second: number | null;
  /** Mirrors the backend; the gauge renders the derived `context` field instead. */
  context_window: number | null;
  /** Last response's prompt + generation; the gauge renders `context` instead. */
  context_used: number | null;
  /** Null when unmeasurable. */
  context: ContextWindow | null;
  /** Null on a thread that has never produced a response. */
  last_request?: LastRequestUsage | null;
}
/** Which bound stopped a blocked run. */
export type RunEndCode =
  | "inactivity"
  | "first_token"
  | "loop"
  | "context_overflow"
  | "turn_limit"
  | "retries"
  | "refusal";
export interface RunEnded extends Base {
  type: "run.ended";
  outcome: "done" | "blocked" | "cancelled";
  detail: string | null;
  /** Absent from an older backend and from endings that no bound caused. */
  code?: RunEndCode | null;
}
export interface RunError extends Base {
  type: "run.error";
  message: string;
  kind: string | null;
}

export interface StepStarted extends Base {
  type: "step.started";
  index: number;
  title: string | null;
}
export interface StepCompleted extends Base {
  type: "step.completed";
  index: number;
}

export interface ThinkingDelta extends Base {
  type: "thinking.delta";
  text: string;
}
export interface AnswerDelta extends Base {
  type: "answer.delta";
  text: string;
}
/** The trailing text and reasoning streamed for a model request that failed and is being
 *  sent again; the retry streams its own. */
export interface AnswerRetracted extends Base {
  type: "answer.retracted";
  text_chars: number;
  thinking_chars: number;
}

/** On a call made from inside a `run_code` script: that call's `tool_call_id`. Absent or
 *  null for a call the model made directly. */
interface Nestable {
  parent_tool_call_id?: string | null;
}
export interface ToolStarted extends Base, Nestable {
  type: "tool.started";
  tool_call_id: string;
  name: string;
  args: Record<string, unknown>;
}
/** The model has named a tool and is still writing its arguments. `args_chars` rises in
 *  throttled steps; `tool.started` with the same id supersedes it. */
export interface ToolPreparing extends Base {
  type: "tool.preparing";
  tool_call_id: string;
  name: string;
  args_chars: number;
  /** The id the call was announced under before the stream changed it. */
  replaces?: string | null;
}
/** `source` is the untrusted fence's attribute, `path` a context file's location.
 *  The cold DTOs carry the same shape. */
export interface ContentPartWire {
  kind: "text" | "untrusted" | "context_file";
  text: string;
  source: string | null;
  path: string | null;
}
export interface ToolCompleted extends Base, Nestable {
  type: "tool.completed";
  tool_call_id: string;
  name: string;
  result: unknown;
  /** The result split into typed parts; `result` stays the raw payload. */
  result_parts?: ContentPartWire[] | null;
  /** What an MCP server returned for the operator alone; the model never got it. */
  operator_parts?: ContentPartWire[] | null;
  diff?: string | null;
  /** Base64 without the data-URI scheme. */
  images?: ToolImage[];
  /** The handle of the sub-agent a delegation call was about. */
  agent?: string | null;
}
export interface ToolImage {
  media_type: string;
  data: string;
}
export interface ToolFailed extends Base, Nestable {
  type: "tool.failed";
  tool_call_id: string;
  name: string;
  error: string;
  /** The failure is the platform's own fault. Absent from older backends. */
  platform?: boolean;
  /** The operator or the permission level refused the call; `error` is what the model
   *  was told. Absent from older backends. */
  denied?: boolean;
  /** With `denied`: the operator sent the call back for a revised attempt. */
  revised?: boolean;
}

export type SpanKind = "run" | "model" | "tool";

/** One finished run, model request or tool call, never its content; also the row shape of
 *  `GET /runs/{id}/trace`. Null tokens and cost mean unreported or unpriced, never zero. */
export interface SpanFields {
  span_id: string;
  trace_id: string;
  parent_span_id: string | null;
  kind: SpanKind;
  agent_name: string;
  model: string | null;
  tool_name: string | null;
  started_at: string;
  duration_ms: number;
  ttft_ms: number | null;
  input_tokens: number | null;
  output_tokens: number | null;
  cache_read_tokens: number | null;
  cache_write_tokens: number | null;
  cost_usd: number | null;
  error_type: string | null;
}
export interface SpanCompleted extends Base, SpanFields {
  type: "span.completed";
}

/** A tool attached a browser to the conversation; not sent when a call reuses one. */
export interface BrowserOpened extends Base {
  type: "browser.opened";
}

/** The agent asked for a plugin's window to open over the app. */
export interface PluginWindowOpened extends Base {
  type: "plugin.window_open";
  conversation_id: string;
  plugin_id: string;
  plugin: string;
  window: string;
  title: string;
  width: number;
  height: number;
  min_width: number;
  min_height: number;
  resizable: boolean;
}

// The View's live head, proxied at `url`, which already carries any entry path.
export interface ViewLive extends Base {
  type: "view.live";
  conversation_id: string;
  url: string;
  title: string | null;
  command: string;
  port: number;
}
export interface ViewLiveStopped extends Base {
  type: "view.live.stopped";
  conversation_id: string;
}
// A `show` mints a version. `preview_artifact_id` + `preview_kind` point at the captured
// bytes of `show(file=…)`, or are both null for a live/auto preview.
export type ViewPreviewKind = "html" | "image" | "text" | "markdown" | "other";
export interface ViewSnapshot extends Base {
  type: "view.snapshot";
  conversation_id: string;
  snapshot_id: string;
  title: string | null;
  created_at: string;
  files_changed: number;
  summary: string;
  preview_kind: ViewPreviewKind | null;
  preview_artifact_id: string | null;
}

export interface ConversationTitled extends Base {
  type: "conversation.titled";
  conversation_id: string;
  title: string;
}

/** `threshold`: the footprint reached the operator's percentage. `overflow`: the provider
 *  refused the request, so the turn folded and retried. Mirrors backend/runs/events/. */
export type CompactionReason = "threshold" | "overflow" | "manual";

/** Mirrors `SummarySection` in `backend/core/compaction_sections.py`. Never parse sections here:
 *  the roster is a security boundary against headings copied from untrusted text.
 *  `key` is the heading verbatim, or empty when nothing parsed; render that without a heading. */
export interface SummarySection {
  key: string;
  body: string;
  /** Shown attributed. Set by section identity, not by finding a fence: some stored
   *  checkpoints quote pages unfenced. */
  untrusted: boolean;
  /** `"machine"` is Anchors (exact paths, ids and numbers); everything else is prose. */
  voice: "prose" | "machine";
}

/** Emitted before the slow summarizer call. The figures are what is about to be folded;
 *  settled ones ride on `conversation.compacted`. */
export interface CompactionStarted extends Base {
  type: "compaction.started";
  conversation_id: string;
  reason: CompactionReason;
  messages: number;
  tokens_estimate: number;
}

/** Raw summarizer output, not the checkpoint (unstripped `<think>`, unfenced tool facts).
 *  Replace it wholesale when `conversation.compacted` lands; never store one. */
export interface CompactionDelta extends Base {
  type: "compaction.delta";
  conversation_id: string;
  text: string;
  /** The summarizer started over; the text streamed so far is discarded first. */
  restart?: boolean;
}

/** The fold did not land and the thread is unchanged, so remove the live fold turn that
 *  `compaction.started` seated. */
export interface CompactionFailed extends Base {
  type: "compaction.failed";
  reason: CompactionReason;
  message: string;
}

/** Marks where the model's replayed view narrows to `summary` plus later turns; the
 *  transcript keeps every turn. Persisted as its own message so a reload matches. */
export interface ConversationCompacted extends Base {
  type: "conversation.compacted";
  conversation_id: string;
  /** The checkpoint message; the divider's key, matching a cold read. */
  message_id: string;
  summary: string;
  /** Counts `ModelMessage`s, not exchanges, so never render it as a turn count. */
  messages_compacted: number;
  /** Char-based estimates of the folded messages and of the summary alone (not the next
   *  turn's footprint); 0 when nothing to report. */
  tokens_before?: number | null;
  tokens_after?: number | null;
  /** The rendered turn the divider follows (a tree node is not one). Null appends. */
  after_message_id: string | null;
  /** Absent from older backends, which only meant `threshold`. */
  reason?: CompactionReason;
  /** Split by the same function as the cold read. The divider falls back to `summary`. */
  sections?: SummarySection[];
  /** Re-read after the briefing: home paths, plus `plan`. Absent from older backends. */
  restored?: string[];
}

/** Context the chassis added that nobody wrote; never render it as a tool call.
 *  `contributor` matches `ContextSegment.id`. `placement`: `instructions` is the cached head,
 *  `prompt` the volatile tail, `summary` a compaction checkpoint. `text` is capped for the wire. */
export interface ContextInjected extends Base {
  type: "context.injected";
  contributor: string;
  placement: "instructions" | "prompt" | "summary";
  tokens: number;
  text: string;
  truncated: boolean;
}

/** Repeat sightings fold by `key` and keep the highest `engagement`:
 *  `listed` < `read` (reached the model) < `cited`.
 *  `url` is null for a corpus passage (`source_id` + `ref`); `snippet` is unfenced and capped.
 *  The cold DTOs carry the same shape. */
export interface CitationWire {
  url: string | null;
  title: string | null;
  key: string;
  kind: "web" | "corpus";
  engagement: "listed" | "read" | "cited";
  snippet: string | null;
  published: string | null;
  retrieved_at: string | null;
  source_id: string | null;
  ref: string | null;
}
export interface CitationAdded extends Base, CitationWire {
  type: "citation.added";
}
export interface ApprovalRequired extends Base {
  type: "approval.required";
  tool_call_id: string;
  name: string;
  args: Record<string, unknown>;
  summary: string;
  explanation: string | null;
  /** Why this call always asks; when set, no standing approval is offered. */
  guard?: string | null;
  /** Why the level asked, as a clause ("it changes your calendar"). */
  auto_reason?: string | null;
}
/** A replay lacks the operator's click, so this retires the card of a still-running call. */
export interface ApprovalDecided extends Base {
  type: "approval.decided";
  tool_call_id: string;
  approved: boolean;
}
/** One answer offered for a question. */
export interface QuestionOption {
  label: string;
  description: string | null;
}
/** Writing an answer instead of picking `options` is always allowed. */
export interface QuestionSpec {
  /** Short label naming the question; empty on a question asked before it had one. */
  header?: string;
  question: string;
  options: QuestionOption[];
  multi_select: boolean;
}
/** Parked on an answer that becomes the tool's result, not a yes or no. One per call. */
export interface QuestionAsked extends Base {
  type: "question.asked";
  tool_call_id: string;
  questions: QuestionSpec[];
}
/** The backend takes `question` from the parked call's arguments, never from the client. */
export interface AnsweredQuestion {
  question: string;
  selections: string[];
  text?: string | null;
}
/** Shows the answer without parsing the tool result; a cold load uses the same pairing. */
export interface QuestionAnswered extends Base {
  type: "question.answered";
  tool_call_id: string;
  answers: AnsweredQuestion[];
}
/** `subagent` is a report from a launched agent; `agent` is one tree agent messaging another.
 *  Never show either as the operator's words. `system` is a chassis reminder (`notice` row). */
export type MessageSource = "operator" | "subagent" | "agent" | "system";
/** Queued for the next model-request boundary; `text` is inline so replay can rebuild it. */
export interface MessageQueued extends Base {
  type: "message.queued";
  message_id: string;
  text: string;
  source?: MessageSource;
  /** The handle of the agent that sent it, when `source` is `agent`. */
  sender?: string | null;
  /** An operator message carrying attachments, file refs or a command: it opens a turn
   *  of its own after this one instead of joining it. */
  turn?: boolean;
  /** The notice's kind (`open-tasks`), when `source` is `system`. */
  notice?: string | null;
}
/** `text` is the full replacement, not a delta. */
export interface MessageEdited extends Base {
  type: "message.edited";
  message_id: string;
  text: string;
}
/** The operator withdrew a queued message before the run consumed it. */
export interface MessageWithdrawn extends Base {
  type: "message.withdrawn";
  message_id: string;
}
/** The hold is the run's: the drain is server-side, so the client cannot hold on its own. */
export interface MessageHeld extends Base {
  type: "message.held";
  message_id: string;
  held: boolean;
}
/** A queued message was handed to the model, in drain order; it then persists as a
 *  normal user message. */
export interface MessageInjected extends Base {
  type: "message.injected";
  message_id: string;
  /** These repeat the queue frame's: a message queued with no live run emitted none. */
  source?: MessageSource;
  text?: string;
  sender?: string | null;
  notice?: string | null;
  queued_at?: string | null;
  /** The turn opened on this message, so it is already the thread's prompt row. */
  opens_turn?: boolean;
}
/** The operator stopped the turn, so the inbox holds everything until they send again
 *  (`waiting`), or they did and it flows again. */
export interface InboxWaiting extends Base {
  type: "inbox.waiting";
  waiting: boolean;
}
/** One task on the agent's running list. `blocked` only occurs when the backend enables
 *  subtasks/dependencies. */
export interface TaskItem {
  id: string;
  content: string;
  status: "pending" | "in_progress" | "completed" | "cancelled" | "blocked";
  /** Present-tense label for the task while it runs ("Reading the config"). */
  active_form?: string | null;
}
/** The whole list, not a delta, so applying it is idempotent on replay. */
export interface TasksUpdated extends Base {
  type: "tasks.updated";
  items: TaskItem[];
}
/** The plan the operator approves. `revision` rises on each resubmission so the panel
 *  treats it as a new arrival. */
export interface PlanUpdated extends Base {
  type: "plan.updated";
  title: string;
  body: string;
  steps: string[];
  status: PlanStatus;
  revision: number;
}
export type PlanStatus = "pending" | "approved" | "revising" | "denied";
/** The run changed the permission level. The client sends its level on every message, so it
 *  must adopt this or overwrite it. */
export interface PermissionChanged extends Base {
  type: "permission.changed";
  level: string;
  /** Why, in one line, for the transcript — "entering plan mode", "plan approved". */
  reason: string;
}
export interface LimitNotice extends Base {
  type: "limit.notice";
  /** Mirrors backend/runs/events/. "search" is never emitted but the wire never narrows. */
  limit:
    | "steps"
    | "tool_calls"
    | "tokens"
    | "time"
    | "loop"
    | "verify"
    | "context"
    | "search"
    /** The agent's own request cap was reached; the work so far is partial. */
    | "turn_limit"
    /** A tool kept failing past its retry budget, which stopped the turn. */
    | "retries"
    /** The model's provider declined the request, so nothing was answered. */
    | "refusal"
    /** Not a stop: the turn carried on past a bound by itself (auto-continue). */
    | "continue";
  message: string;
  /** The persisted `blocked_reason` when the bound blocked the turn. The toast picks its
   *  remedy from this, since two context stops share one `limit`. */
  detail?: string | null;
}

/** Mirrored verbatim from `agent/model_errors.py`; the "Compact and retry" control keys on
 *  this `blocked_reason`, live and on reload. */
export const CONTEXT_OVERFLOW_DETAIL = "context window exceeded";

/** Mirrored from `agent/model_errors.py`: overflow after a fold, so never offer "Compact and
 *  retry" (it would resend the same oversized request). */
export const CONTEXT_OVERFLOW_AFTER_FOLD_DETAIL =
  "context window exceeded after compaction";

export type RunEvent =
  | RunQueued
  | RunDequeued
  | RunStarted
  | RunMetrics
  | RunEnded
  | RunError
  | StepStarted
  | StepCompleted
  | ThinkingDelta
  | AnswerDelta
  | AnswerRetracted
  | ToolPreparing
  | ToolStarted
  | ToolCompleted
  | ToolFailed
  | SpanCompleted
  | BrowserOpened
  | PluginWindowOpened
  | ViewLive
  | ViewLiveStopped
  | ViewSnapshot
  | ConversationTitled
  | CompactionStarted
  | CompactionDelta
  | CompactionFailed
  | ConversationCompacted
  | ContextInjected
  | CitationAdded
  | ApprovalRequired
  | ApprovalDecided
  | QuestionAsked
  | QuestionAnswered
  | MessageQueued
  | MessageEdited
  | MessageHeld
  | MessageWithdrawn
  | MessageInjected
  | InboxWaiting
  | TasksUpdated
  | PlanUpdated
  | PermissionChanged
  | LimitNotice;

/** The stream reader stops on these. */
export function isTerminal(event: RunEvent): boolean {
  return event.type === "run.ended" || event.type === "run.error";
}
