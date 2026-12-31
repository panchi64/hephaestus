/** Chat feature data contracts. Screens depend on these types; the mappers under
 *  `data/` translate backend responses and events into them. */

import type { ActionTone } from "~/ui";
import type { ChatActivity, ChatOutcome } from "~/lib/runState";
import type {
  CompactionReason,
  ContextInjected,
  ContextWindow,
  SummarySection,
  ViewPreviewKind,
} from "~/lib/stream";

export type { CompactionReason };

/** Computed by the backend; the UI never computes it. */
export type ContextUsage = ContextWindow;

/** Cumulative over the conversation and derived only by the backend.
 *  `null` means unmeasured, not `0`; the UI omits it. */
export interface ConversationStats {
  /** Completed operator exchanges on the active path. */
  turns: number;
  /** Model round-trips those turns took between them — always ≥ `turns`. */
  steps: number;
  toolCalls: number;
  /** Prompt and generation tokens summed across the path. */
  inputTokens: number | null;
  outputTokens: number | null;
  /** Provider-reported cached share of prompt tokens, 0–1. */
  cacheHitRatio: number | null;
  /** Wall-clock the model was working, and the tools were running, in ms. */
  llmMs: number | null;
  toolMs: number | null;
  /** Mean time to first content, in ms, over the responses that produced any. */
  ttftAvgMs: number | null;
  /** Generation throughput, output tokens per second of model time. */
  tokensPerSecond: number | null;
  /** Dollars at list price, and what caching saved; null without a published price. */
  costUsd: number | null;
  savedUsd: number | null;
  /** Totals would hide a fallback model or a cold cache. Null before the first response. */
  lastRequest: LastRequest | null;
}

/** One request's own figures. Every token field is null when the provider reported
 *  nothing, never 0. */
export interface LastRequest {
  /** The model that actually answered, provider-prefixed when reported
   *  (`openai:qwen3-32b`). Not necessarily the model the thread is bound to. */
  route: string | null;
  inputTokens: number | null;
  outputTokens: number | null;
  cacheReadTokens: number | null;
  cacheWriteTokens: number | null;
  costUsd: number | null;
  /** Anthropic cache diagnostics, e.g. `system_changed`. */
  cacheMissReason: string | null;
  cacheMissedTokens: number | null;
}

/** `compaction` (a fold divider) and `subagent` (a report, not the operator's words) carry
 *  their text in `content` and have no actions. */
export type Role = "user" | "assistant" | "compaction" | "subagent" | "notice";

/** `source` is the untrusted fence's attribute, `path` a context file's location. */
export interface ContentPart {
  kind: "text" | "untrusted" | "context_file";
  text: string;
  source?: string;
  path?: string;
}

export type ToolStatus = "preparing" | "running" | "ok" | "error";

export function isLiveStatus(status: ToolStatus): boolean {
  return status === "preparing" || status === "running";
}

export interface ToolInvocation {
  id: string;
  /** Namespaced tool name, e.g. "memory.recall". */
  name: string;
  /** Summary of every argument. */
  args: string;
  /** The salient argument for the collapsed row; the row falls back to `args`. */
  detail?: string;
  /** The model's `narration` argument; takes precedence over `detail` in the row. */
  narration?: string;
  status: ToolStatus;
  /** Characters of arguments streamed so far while `status='preparing'`. */
  argsChars?: number;
  /** A short result summary, e.g. "12 entries" or "exit 0". */
  outcome?: string;
  result?: string;
  /** `result` stays the raw text, for copy and as the fallback. */
  resultParts?: ContentPart[];
  /** What an MCP server returned for the operator alone; the model never got it. */
  operatorParts?: ContentPart[];
  /** A file write's unified diff, shown in place of the arguments. */
  diff?: string;
  error?: string;
  /** The platform's own fault; marked so the bug stays visible. */
  platform?: boolean;
  /** Refused by the operator or permission level, so it never ran. */
  denied?: boolean;
  /** With `denied`: the operator sent it back for a revised attempt. */
  revised?: boolean;
  /** The handle of the sub-agent a delegation call was about, once it has returned. */
  agent?: string;
  images?: ToolImage[];
  /** For a command call that is not a terminal, such as a backgrounded shell process. */
  boundary?: CommandBoundaryFacts;
  /** The code a `run_code` call ran, separate from `args`. */
  script?: string;
  /** The calls a `run_code` script made, in start order. */
  children?: ToolInvocation[];
}

/** `data` is base64 without the data-URI scheme. */
export interface ToolImage {
  mediaType: string;
  data: string;
}

/** From `approval.required`; the run resumes on the same stream. */
export interface Approval extends ApprovalCautions {
  toolCallId: string;
  name: string;
  args: Record<string, unknown>;
  summary: string;
  explanation?: string;
  /** Why the Auto level parked this call ("it runs on the host"). Absent at other levels. */
  autoReason?: string;
  /** A decision 409'd because the run resumed elsewhere. Non-interactive; a refetch
   *  reconciles. */
  stale?: boolean;
}

export interface QuestionOption {
  label: string;
  description?: string;
}

/** One question inside a parked `ask_user_question` call. */
export interface QuestionSpec {
  /** Short label naming the question; empty on one asked before it had one. */
  header: string;
  question: string;
  options: QuestionOption[];
  /** Writing an answer instead is always allowed. */
  multiSelect: boolean;
}

/** The backend takes `question` from the parked call's arguments, never from the client. */
export interface AnsweredQuestion {
  question: string;
  selections: string[];
  text?: string;
}

/** Tests length: a malformed `ask_user` parses to no questions and an empty reply list. */
export const isAnswered = (question: Question): boolean =>
  (question.answers?.length ?? 0) > 0;

/** A parked `ask_user` call, answered in one submit. */
export interface Question {
  toolCallId: string;
  questions: QuestionSpec[];
  /** Same meaning and reconciliation as `Approval.stale`. */
  stale?: boolean;
  /** Positional per question; present moves the call from the dock to the transcript. */
  answers?: AnsweredQuestion[];
}

/** Lifecycle of a host-machine command (`run_host_command`). */
export type HostCommandPhase =
  | "pending" // awaiting the operator's approval
  | "running" // approved; executing on the host
  | "ok" // finished, exit 0
  | "error" // finished non-zero, or the launch failed
  | "denied" // the operator refused it
  | "stale"; // a decision 409'd — already resolved elsewhere (see `Approval.stale`)

/** The reach a command declared (VM offline, VM with allowed domains, host), checked
 *  against every path it names before it runs. */
export type CommandReach = "offline" | "network" | "host";

/** A command's declared reach and what enforced it, for terminals and background calls. */
export interface CommandBoundaryFacts {
  reach?: CommandReach;
  /** Not implied by `reach`: a host with no sandbox primitive has no fence. */
  fenced?: boolean;
  /** Present only when `fenced` is false. */
  unfencedReason?: string;
  /** Whether a VM command actually had the network, which can differ from `reach`. */
  network?: boolean;
  /** Explains a permission failure as the fence holding, not a broken command. */
  fenceNote?: string;
  /** A host the gateway refused; the operator can allow it for this thread. */
  deniedHost?: string;
}

export interface ApprovalCautions {
  /** Why this call always asks; when set, no standing approval is offered. */
  guard?: string;
}

/** A terminal row, folded from run events or the persisted tool call, keyed by `toolCallId`. */
export interface HostCommand extends CommandBoundaryFacts, ApprovalCautions {
  toolCallId: string;
  /** Several tools render as terminals and grants are recorded per tool name. */
  name: string;
  command: string;
  explanation?: string;
  /** As on `Approval`. */
  autoReason?: string;
  phase: HostCommandPhase;
  /** Null means it timed out; undefined means it has not run. */
  exitCode?: number | null;
  stdout?: string;
  stderr?: string;
  timedOut?: boolean;
  /** A short failure hint, or a launch error. */
  error?: string;
  /** Wall clock around the spawn. */
  elapsedMs?: number;
}

/** A captured static preview, its bytes at `/views/{artifactId}/content`.
 *  Absent means a live or auto-picked preview. */
export interface ViewPreviewRef {
  kind: ViewPreviewKind;
  artifactId: string;
}

/** The View's running server (`view.live`). */
export interface ViewLiveRef {
  url: string;
  title?: string;
}

/** A conversation-scoped View version minted by a `show`, browsed at `/views/snapshots/{id}/…`.
 *  `summary` is a change tally, e.g. `"+2 ~1 -0"`. */
export interface ViewSnapshotRef {
  snapshotId: string;
  title?: string;
  createdAt: string;
  filesChanged: number;
  summary: string;
  preview: ViewPreviewRef | null;
  /** Pinned by the operator (`POST /views/snapshots/{id}/keeper`). */
  keeper?: boolean;
}

/** `status` is relative to the prior snapshot. */
export interface SnapshotFile {
  path: string;
  status: "added" | "modified" | "unchanged";
}

/** `diff` is empty for binary or unchanged files. */
export interface SnapshotDiff {
  path: string;
  status: "added" | "modified" | "removed";
  diff: string;
}

/** A turn's blocks are in emission order; deltas fold onto a trailing block of the same
 *  kind. `id` is stable for keyed rendering. */
export type AssistantBlock =
  | ThinkingBlock
  | TextBlock
  | ToolBlock
  | ContextBlock
  | HostCommandBlock
  | ApprovalBlock
  | QuestionBlock
  | ViewVersionBlock
  | ViewLiveBlock;

export type BlockKind = AssistantBlock["kind"];

export interface ThinkingBlock {
  kind: "thinking";
  id: string;
  text: string;
}
export interface TextBlock {
  kind: "text";
  id: string;
  text: string;
}
export interface ToolBlock {
  kind: "tool";
  id: string;
  tool: ToolInvocation;
}
/** Text the chassis injected (`context.injected`); it must not read as the model's work. */
export interface ContextBlock {
  kind: "context";
  id: string;
  injection: ContextInjection;
}

/** `truncated` marks a wire-capped `text`; `tokens` always covers the whole block. */
export interface ContextInjection {
  contributor: string;
  placement: ContextInjected["placement"];
  tokens: number;
  text: string;
  truncated: boolean;
}

/** One fold in flight. It rides a compaction turn because a hand-started fold has no
 *  assistant turn. */
export interface CompactionProgress {
  reason: CompactionReason;
  messages: number;
  /** Char-based, like the gauge. */
  tokensEstimate: number;
  /** Raw `compaction.delta` text (unfenced): display only, discarded when the fold settles. */
  summary?: string;
  done?: boolean;
}

export interface HostCommandBlock {
  kind: "host_command";
  id: string;
  command: HostCommand;
}
/** Not rendered on the rail: `ParkDock` reads pending approvals from these blocks, and
 *  `blocks.ts` filters them out of the transcript. */
export interface ApprovalBlock {
  kind: "approval";
  id: string;
  approval: Approval;
}
/** Rendered in the dock while unanswered. */
export interface QuestionBlock {
  kind: "question";
  id: string;
  question: Question;
}
/** An inline chip referencing a `ViewSnapshotRef` by id. */
export interface ViewVersionBlock {
  kind: "view_version";
  id: string;
  snapshotId: string;
  title?: string;
  /** Null or absent means a live/auto preview. */
  previewKind?: ViewPreviewKind | null;
}
export interface ViewLiveBlock {
  kind: "view_live";
  id: string;
  live: ViewLiveRef;
}
/** From `citation.added`; its display number is its position in the Sources row. */
export interface Citation {
  /** Null for a corpus passage; read `kind` before rendering a link. */
  url: string | null;
  title?: string;
  /** Repeat sightings fold by this. */
  key: string;
  kind: "web" | "corpus";
  /** `listed` < `read` (reached the model) < `cited`; the highest sighting wins. */
  engagement: "listed" | "read" | "cited";
  snippet?: string;
  /** Unparsed provider date, any format. */
  published?: string;
  retrievedAt?: string;
  sourceId?: string;
  ref?: string;
}

/** Mirrors `core/citations.ENGAGEMENT_ORDER`. */
export const ENGAGEMENT_ORDER: Record<Citation["engagement"], number> = {
  listed: 0,
  read: 1,
  cited: 2,
};

export interface ChatMessage {
  id: string;
  role: Role;
  /** `subagent` rows: the sender of an agent-to-agent message. */
  author?: string;
  /** `subagent` rows: the agent that reported. */
  reporter?: string;
  /** Empty for assistant turns, whose answer lives in the `text` blocks. */
  content: string;
  /** User turns: parts split out of the bubble, such as attachment text. */
  parts?: ContentPart[];
  /** `notice` rows: the kind, e.g. `open-tasks`. */
  notice?: string;
  /** Assistant turns: the source of truth for what the turn rendered. */
  blocks?: AssistantBlock[];
  /** In citation order. */
  citations?: Citation[];
  /** A bound stopped the run; shown inline with `blockedDetail`. */
  blocked?: boolean;
  blockedDetail?: string;
  /** Needed to approve or cancel the run. */
  runId?: string;
  streaming?: boolean;
  /** True until the first event: `run.started` waits on the concurrency semaphore. */
  queued?: boolean;
  /** The model request failed and is being sent again; until the model answers it. */
  retrying?: boolean;
  /** Reconnects ran out with no terminal event, so the run may be alive; offers re-attach. */
  detached?: boolean;
  createdAt: string;
  model?: string;
  /** 0-based position among sibling versions (branches). */
  versionIndex?: number;
  /** Total sibling versions (≥1); >1 means it can be cycled. */
  versionCount?: number;
  pinned?: boolean;
  attachmentIds?: string[];
  /** Workspace-relative paths named with `@`. */
  fileRefs?: string[];
  /** The slash command the message was sent with, as it was typed, without its `/`. */
  command?: string;
  /** Compaction dividers: messages (not turns) and char-based estimates of the folded text
   *  and its summary. Always sent, so guard with `> 0`, not presence. */
  foldedMessages?: number;
  tokensBefore?: number;
  tokensAfter?: number;
  /** Absent on checkpoints stored without a reason. */
  compactionReason?: CompactionReason;
  /** Parsed only by the backend (a security boundary); the divider falls back to `content`. */
  summarySections?: SummarySection[];
  /** Files (and `plan`) the fold re-read after the briefing. */
  restored?: string[];
  /** Only while a fold is in flight; on `conversation.compacted` this turn is dropped and the
   *  settled one seated at the fold boundary (`foldAnchor.ts`). */
  compaction?: CompactionProgress;
}

/** Present on a cold read taken mid-stream, so the client can reattach and replay. */
export interface ActiveRun {
  id: string;
  /** A fold has no assistant turn to seed. */
  kind: string;
  status: string;
  lastSeq: number;
  /** The streaming answer goes directly after this row. Null for a fold, or until recorded. */
  promptMessageId: string | null;
}

export interface ChatSession {
  id: string;
  title: string;
  /** No stored title yet, so `title` is the derived fallback. */
  untitled: boolean;
  /** Filed in the Private area. */
  private: boolean;
  messages: ChatMessage[];
  context: ContextUsage | null;
  /** Null for a thread that never ran. */
  stats: ConversationStats | null;
  /** Set only while a turn is still streaming server-side. */
  activeRun: ActiveRun | null;
  /** Newest last. */
  snapshots: ViewSnapshotRef[];
  permission: PermissionLevel;
  /** "" runs at the endpoint's effort. */
  effort: string;
}

export type { ChatActivity, ChatOutcome };

export interface ChatSummary {
  id: string;
  title: string;
  updatedAt: string;
  createdAt: string;
  messageCount: number;
  preview?: string;
  /** Written by the backend once the thread idles; often absent. */
  workSummary?: string;
  /** The model of the latest answer. */
  model?: string;
  activity?: ChatActivity;
  /** Set only for an `awaiting_input` thread. */
  awaitingKind?: ActionTone;
  /** Read only at rest: it can be set alongside `activity`, which wins. */
  lastOutcome?: ChatOutcome;
  /** The project directory's basename, never a path. */
  workspace?: string;
  /** The rail groups by this, since two directories can share a basename. */
  projectId?: string;
  /** Absent for the default agent. */
  agentName?: string;
  parentId?: string;
  /** Filed in the PIN-locked Private area. */
  private?: boolean;
  /** Sub-agents outlive the thread's turn, so `activity` says nothing of them. */
  agentsWorking?: number;
  agentsWaiting?: number;
}

/** The backend's `services/permissions` vocabulary, persisted on the thread and changed by
 *  sending at a different level. */
export type PermissionLevel = "plan" | "auto" | "full";

export interface PermissionLevelSpec {
  id: PermissionLevel;
  /** Plain words; the id is backend vocabulary. */
  label: string;
  /** Its first word, for a composer too narrow for the label. */
  short: string;
  description: string;
}

/** Ordered by latitude. */
export const PERMISSION_LEVELS: readonly PermissionLevelSpec[] = [
  {
    id: "plan",
    label: "Plan only",
    short: "Plan",
    description: "Read only. Ends in a plan for you to approve.",
  },
  {
    id: "auto",
    label: "Auto",
    short: "Auto",
    description:
      "Works on its own inside its computer; asks before anything that leaves it.",
  },
  // A warning rather than a summary: it is read just before choosing this level.
  {
    id: "full",
    label: "Full access",
    short: "Full",
    description:
      "Nothing stops for you: mail, uploads, credentials and signed-in pages run unasked.",
  },
];

/** For `/level`: accepts id or label, since the control shows only labels. */
export function parsePermissionLevel(value: string): PermissionLevel | null {
  const word = value.trim().toLowerCase();
  return (
    PERMISSION_LEVELS.find(
      (spec) => spec.id === word || spec.label.toLowerCase() === word,
    )?.id ?? null
  );
}

/** The composer's Shift+Tab cycle. It never lands on `full`, which asks nothing and must be
 *  named. */
export function nextPermissionLevel(level: PermissionLevel): PermissionLevel {
  const cycle = PERMISSION_LEVELS.filter((spec) => spec.id !== "full");
  const at = cycle.findIndex((spec) => spec.id === level);
  // `-1` (full) wraps to the head of the list.
  return cycle[(at + 1) % cycle.length]!.id;
}

/** Mirrors the backend's `DEFAULT_PERMISSION` for new threads. */
export const DEFAULT_PERMISSION_LEVEL: PermissionLevel = "auto";

/** The backend's `STRICTEST_PERMISSION`, used for unknown readings: every send persists its
 *  level, so an unknown one must not widen a narrowed thread. */
export const STRICTEST_PERMISSION_LEVEL: PermissionLevel = "plan";

/** No value gets the default; an unreadable one degrades to the strictest, as the backend
 *  does, so it can never widen access. */
export function permissionLevel(value: string | undefined): PermissionLevel {
  if (!value) return DEFAULT_PERMISSION_LEVEL;
  return PERMISSION_LEVELS.some((spec) => spec.id === value)
    ? (value as PermissionLevel)
    : STRICTEST_PERMISSION_LEVEL;
}

/** `selections` are labels exactly as offered; the server checks them against the call. */
export interface QuestionReply {
  selections: string[];
  text?: string;
}

/** `replies` is positional, one per question. */
export interface QuestionAnswer {
  tool_call_id: string;
  replies: QuestionReply[];
}

/** One decision in an approval response (mirrors the backend's shape). */
export interface ApprovalDecision {
  tool_call_id: string;
  approved: boolean;
  message?: string;
  override_args?: Record<string, unknown>;
  /** Read only on approval: "conversation" also records a grant on the tool for the thread. */
  scope?: "once" | "conversation";
  /** Read only on refusal: "deny" (default) refuses, "revise" asks for a new version. */
  intent?: "deny" | "revise";
}

/** The submitted plan document. `revision` tells a resubmission from a re-render. */
export interface PlanDocument {
  title: string;
  body: string;
  steps: string[];
  status: PlanStatus;
  revision: number;
}

/** Only `pending` waits on the operator. */
export type PlanStatus = "pending" | "approved" | "revising" | "denied";

/** A revocable per-thread auto-approval grant; its TTL stays backend-side. */
export interface ApprovalGrant {
  /** Namespaced, e.g. "calendar_create_event". */
  toolName: string;
}

/** `override` is the per-chat choice (`null` inherits); `effective` is what the UI renders. */
export interface CompactionState {
  override: boolean | null;
  effective: boolean;
}
