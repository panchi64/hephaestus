/** Pure shaping of an assistant turn's `blocks` for rendering and copy; no Solid or DOM. */

import { isAnswered, isLiveStatus } from "./model";
import type {
  AssistantBlock,
  BlockKind,
  TextBlock,
  ToolInvocation,
} from "./model";

/** The answer text. Blank passages, which models emit between tool batches, are dropped. */
export function answerText(blocks: AssistantBlock[] | undefined): string {
  return (blocks ?? [])
    .filter((b): b is TextBlock => b.kind === "text")
    .map((b) => b.text)
    .filter((text) => text.trim())
    .join("\n\n");
}

/** For COPY REASONING. */
export function reasoningText(blocks: AssistantBlock[] | undefined): string {
  return (blocks ?? [])
    .filter((b) => b.kind === "thinking")
    .map((b) => b.text)
    .join("\n\n");
}

export function hasReasoning(blocks: AssistantBlock[] | undefined): boolean {
  return (blocks ?? []).some((b) => b.kind === "thinking");
}

/** The kinds that are work rather than words or results. Which of them also show in the chat
 *  is separate (`staysInChat`). */
const WORK: ReadonlySet<BlockKind> = new Set([
  "thinking",
  "tool",
  "context",
  "host_command",
]);

/** Whether a turn has any collapsible layer worth an expand-all control. */
export function hasLayers(blocks: AssistantBlock[] | undefined): boolean {
  return (blocks ?? []).some((b) => WORK.has(b.kind));
}

/** Whether the model has taken a step, which injected context is not. */
export const hasSteps = (blocks: AssistantBlock[] | undefined): boolean =>
  (blocks ?? []).some(({ kind }) => kind !== "context" && WORK.has(kind));

/** What a call came back with, for the plain-text export. */
function callOutcome(t: ToolInvocation): string {
  return t.error ? `error: ${t.error}` : (t.result ?? "");
}

/** A turn as plain text for COPY MESSAGE, in the order things happened. */
export function assembleTranscript(
  blocks: AssistantBlock[] | undefined,
): string {
  const parts: string[] = [];
  for (const b of blocks ?? []) {
    switch (b.kind) {
      case "thinking":
        parts.push(`REASONING\n${b.text}`);
        break;
      case "text":
        parts.push(b.text);
        break;
      case "tool": {
        const t = b.tool;
        // `formatArgs` strips the narration from `args`, so add it back.
        const why = t.narration ? `# ${t.narration}\n` : "";
        // A script and its calls are outside `args` and the block list.
        const script = t.script ? `\n${t.script}` : "";
        const calls = (t.children ?? [])
          .map((c) => `\n  ${c.name}(${c.args}) -> ${callOutcome(c)}`)
          .join("");
        parts.push(
          `${why}${t.name}(${t.args})${script} -> ${callOutcome(t)}${calls}`,
        );
        break;
      }
      case "context":
        // Labelled so it can't read as something the operator or model said.
        parts.push(
          `CONTEXT INJECTED (${b.injection.contributor})\n${b.injection.text}`,
        );
        break;
      case "host_command": {
        const c = b.command;
        const out = c.error ?? c.stdout ?? "";
        parts.push(`$ ${c.command}${out ? `\n${out}` : ""}`);
        break;
      }
      case "approval":
        parts.push(
          `APPROVAL REQUIRED: ${b.approval.name} — ${b.approval.summary}`,
        );
        break;
      case "question":
        parts.push(
          (
            b.question.answers ??
            b.question.questions.map((q) => ({
              question: q.question,
              selections: [] as string[],
              text: undefined as string | undefined,
            }))
          )
            .map((a) => {
              const said = [a.selections.join(", "), a.text]
                .filter(Boolean)
                .join(" — ");
              return said
                ? `ASKED: ${a.question}\nANSWERED: ${said}`
                : `ASKED: ${a.question}`;
            })
            .join("\n"),
        );
        break;
      case "view_version":
        parts.push(`[view version: ${b.title ?? "version"}]`);
        break;
      case "view_live":
        parts.push(`[live view: ${b.live.url}]`);
        break;
    }
  }
  return parts.join("\n\n");
}

export interface BlockGroup {
  id: string;
  kind: BlockKind;
  blocks: AssistantBlock[];
}

// A park resumes on one body covering every pending call, so its commands share a card.
// Assumes a park's calls arrive contiguously in the stream.
const AGGREGATED: ReadonlySet<BlockKind> = new Set(["host_command"]);

/** Answered in `ParkDock`, so not rendered while waiting. Filtered here rather than never
 *  folded: the dock reads pending blocks. An answered question returns to the transcript. */
const DOCKED: ReadonlySet<BlockKind> = new Set(["approval", "question"]);

const isDocked = (b: AssistantBlock): boolean =>
  DOCKED.has(b.kind) && !(b.kind === "question" && isAnswered(b.question));

export function groupBlocks(
  blocks: AssistantBlock[] | undefined,
): BlockGroup[] {
  const groups: BlockGroup[] = [];
  for (const b of blocks ?? []) {
    if (isDocked(b)) continue;
    const last = groups[groups.length - 1];
    if (last && last.kind === b.kind && AGGREGATED.has(b.kind)) {
      last.blocks.push(b);
    } else {
      groups.push({ id: b.id, kind: b.kind, blocks: [b] });
    }
  }
  return groups;
}

function hasLiveHost(group: BlockGroup): boolean {
  return group.blocks.some(
    (b) =>
      b.kind === "host_command" &&
      (b.command.phase === "pending" || b.command.phase === "running"),
  );
}

function hasLiveTool(group: BlockGroup): boolean {
  return group.blocks.some(
    (b) => b.kind === "tool" && isLiveStatus(b.tool.status),
  );
}

/** Only platform faults: ordinary failures are routine work the model recovers from. */
function hasPlatformFailure(group: BlockGroup): boolean {
  return group.blocks.some(
    (b) => b.kind === "tool" && b.tool.status === "error" && !!b.tool.platform,
  );
}

function hasImages(group: BlockGroup): boolean {
  return group.blocks.some((b) => b.kind === "tool" && b.tool.images?.length);
}

/** Its row keeps following the sub-agent after the call returns. */
export const isLaunch = (tool: ToolInvocation): boolean =>
  tool.name === "agents_spawn" && tool.agent !== undefined;

/** How many sub-agents a turn has launched so far, a script's launches included. */
export const launchCount = (blocks: AssistantBlock[] | undefined): number =>
  (blocks ?? [])
    .flatMap((b) =>
      b.kind === "tool" ? [b.tool, ...(b.tool.children ?? [])] : [],
    )
    .filter(isLaunch).length;

/** Work the operator has to see without opening the log. */
function staysInChat(group: BlockGroup): boolean {
  return (
    hasLiveHost(group) ||
    hasPlatformFailure(group) ||
    hasImages(group) ||
    group.blocks.some((b) => b.kind === "tool" && isLaunch(b.tool))
  );
}

/** Whitespace-only text between tool batches renders nothing, so it must not split a stretch
 *  of steps. */
function isBlankText(group: BlockGroup): boolean {
  return group.kind === "text" && !(group.blocks[0] as TextBlock).text.trim();
}

/** Live by state, not position: parallel calls make several groups live. */
export function liveToolGroupIds(groups: BlockGroup[]): Set<string> {
  return new Set(groups.filter(hasLiveTool).map((g) => g.id));
}

/** Every tool call in flight across a turn, in order. */
export function runningTools(
  blocks: AssistantBlock[] | undefined,
): ToolInvocation[] {
  return (blocks ?? []).flatMap((b) =>
    b.kind === "tool" && isLiveStatus(b.tool.status) ? [b.tool] : [],
  );
}

/** The longest passage still taken for a remark made between two steps. */
const REMARK_CHARS = 280;

/** Markdown that a remark doesn't use: a second paragraph, a list, a heading, a quote, a
 *  table, or a code fence. */
const STRUCTURED = /\n\s*\n|^\s*(?:(?:[-*+]|\d+[.)]|#{1,6})\s|>|\||```|~~~)/m;

/** Whether a passage reads as a remark about the work. A model may write its whole answer and
 *  then make one more call, so length and shape decide, not position alone. */
export function isWorkingMessage(text: string): boolean {
  const said = text.trim();
  return said.length <= REMARK_CHARS && !STRUCTURED.test(said);
}

/** Calls a model makes around an answer rather than towards one. */
const BOOKKEEPING: ReadonlySet<string> = new Set([
  "memory_remember",
  "memory_update",
  "memory_forget",
  "memory_consolidate",
  "tasks_write",
]);

/** Whether a group is a step towards the answer, which thinking alone doesn't show. */
const isProgress = ({ kind, blocks }: BlockGroup): boolean =>
  kind === "host_command" ||
  (kind === "tool" &&
    blocks.some((b) => b.kind === "tool" && !BOOKKEEPING.has(b.tool.name)));

/** What the log beside the chat holds, in the order it happened. */
export type TrailEntry =
  | { kind: "note"; id: string; group: BlockGroup }
  | {
      kind: "steps";
      /** The first row a reload keeps: the reseat drops live-only context. */
      id: string;
      /** Every step, those shown in the chat included. */
      groups: BlockGroup[];
      /** The steps the log itself draws. */
      rows: BlockGroup[];
    };

/** Whether the log has anything to show that the chat doesn't. */
export const opensOntoSomething = (trail: TrailEntry[]): boolean =>
  trail.some((entry) => entry.kind === "note" || entry.rows.length > 0);

export interface TurnSplit {
  /** What the chat draws, in block order. */
  main: BlockGroup[];
  /** A message in the chat that isn't the turn's last word: the latest one while the turn
   *  works on after it, or the one kept above a short ending. */
  dimId: string | null;
  trail: TrailEntry[];
}

/** Divides a turn between the chat and the log beside it. A remark leaves the chat when a
 *  newer message replaces it, never when a step follows it, so the chat is never emptied.
 *  Only what is between the two messages decides, so nothing later in the turn moves one.
 *
 *  A finished turn whose last message is itself a remark keeps the one before it as well: the
 *  answer may have come before the last check ("All tests pass."). */
export function splitTurn(
  groups: BlockGroup[],
  opts: { streaming?: boolean } = {},
): TurnSplit {
  // The live tail counts though it is blank: a streaming passage starts so, with the caret.
  const shown = groups.filter(
    (group, i) =>
      !isBlankText(group) || (opts.streaming && i === groups.length - 1),
  );
  const isMessage = (group: BlockGroup): boolean =>
    group.kind === "text" && !isBlankText(group);
  const latest = shown.findLastIndex(isMessage);
  const lastWork = shown.findLastIndex(({ kind }) => WORK.has(kind));
  const readsAsRemark = (group: BlockGroup): boolean =>
    isWorkingMessage((group.blocks[0] as TextBlock).text);
  const endsShort =
    !opts.streaming && latest >= 0 && readsAsRemark(shown[latest]);
  let dimId =
    opts.streaming && latest >= 0 && lastWork > latest
      ? shown[latest].id
      : null;

  const main: BlockGroup[] = [];
  const trail: TrailEntry[] = [];
  let run: BlockGroup[] = [];
  const endRun = (): void => {
    if (run.length > 0)
      trail.push({
        kind: "steps",
        id: (run.find(({ kind }) => kind !== "context") ?? run[0]).id,
        groups: run,
        rows: run.filter((group) => !staysInChat(group)),
      });
    run = [];
  };
  shown.forEach((group, i) => {
    if (WORK.has(group.kind)) {
      run.push(group);
      if (staysInChat(group)) main.push(group);
      return;
    }
    if (group.kind !== "text") {
      main.push(group);
      return;
    }
    endRun();
    const next = shown.findIndex((later, j) => j > i && isMessage(later));
    const remark =
      next > 0 && shown.slice(i, next).some(isProgress) && readsAsRemark(group);
    const kept = remark && endsShort && next === latest;
    if (kept) dimId = group.id;
    if (remark && !kept) trail.push({ kind: "note", id: group.id, group });
    else main.push(group);
  });
  endRun();
  return { main, dimId, trail };
}
