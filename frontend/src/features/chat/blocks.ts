/** Pure shaping of an assistant turn's `blocks` for rendering and copy; no Solid or DOM. */

import { isAnswered, isLiveStatus } from "./model";
import type {
  AssistantBlock,
  BlockKind,
  TextBlock,
  ToolInvocation,
} from "./model";

/** Groups needed to fold into a work log. One, because what must stay visible is pinned by
 *  its own rule; a higher floor leaves stray work on the rail. */
export const WORK_LOG_MIN_RUN = 1;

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

/** The kinds the work log holds. Membership is by kind so a turn keeps one log; visibility
 *  is separate (`pinsRunInline`). */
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

/** Only platform faults pin: ordinary failures are routine work the model recovers from. */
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

/** Work that stays on screen whatever folds. Platform failures and images are pinned but are
 *  not live: `liveToolGroupIds` marks only what is running now. */
function pinsRunInline(group: BlockGroup): boolean {
  return (
    hasLiveTool(group) ||
    hasLiveHost(group) ||
    hasPlatformFailure(group) ||
    hasImages(group) ||
    group.blocks.some((b) => b.kind === "tool" && isLaunch(b.tool))
  );
}

/** Process the operator needn't read inline. Answer text, View chips and answered questions
 *  are results, so they never fold. */
function isCollapsible(group: BlockGroup): boolean {
  if (group.kind === "thinking") return true;
  if (group.kind === "context") return true;
  if (group.kind === "tool" || group.kind === "host_command")
    return !pinsRunInline(group);
  return false;
}

/** Whitespace-only text between tool batches renders nothing, so it must not split a log. */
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

/** A work log row, and whether the fold may hide it. */
export interface WorkLogEntry {
  group: BlockGroup;
  /** Shown even when the log is shut: `pinsRunInline` or the live tail. */
  pinned: boolean;
}

export type LayoutItem =
  | { type: "group"; group: BlockGroup }
  /** `ordinal` is the log's position among the turn's work logs. */
  | { type: "worklog"; entries: WorkLogEntry[]; ordinal: number };

/** A stable `<For>` key: the plan mints fresh objects each call. A work log is keyed by
 *  position because the reseat drops the live-only context rows it usually starts with. */
export function layoutItemKey(item: LayoutItem): string {
  return item.type === "worklog" ? `w:${item.ordinal}` : `g:${item.group.id}`;
}

/** Keys open state by the first row a reload keeps: a context-only log drops out at the
 *  reseat, which would shift position-based keys onto the wrong log. */
export function workLogStateKey(
  item: Extract<LayoutItem, { type: "worklog" }>,
): string {
  const kept = item.entries.find((e) => e.group.kind !== "context");
  return kept ? `g:${kept.group.id}` : layoutItemKey(item);
}

export function planTurnLayout(
  groups: BlockGroup[],
  opts: { streaming?: boolean } = {},
): LayoutItem[] {
  // While streaming, the trailing group is "live" — keep it inline, never folded.
  const activeIndex = opts.streaming ? groups.length - 1 : -1;
  const items: LayoutItem[] = [];
  let run: WorkLogEntry[] = [];
  let logs = 0;
  const flush = (): void => {
    if (run.length >= WORK_LOG_MIN_RUN) {
      items.push({ type: "worklog", entries: run, ordinal: logs++ });
    } else {
      for (const entry of run)
        items.push({ type: "group", group: entry.group });
    }
    run = [];
  };
  groups.forEach((group, i) => {
    const active = i === activeIndex;
    // The live tail is exempt: a streaming block starts blank but carries the caret.
    if (!active && isBlankText(group)) return;
    if (!WORK.has(group.kind)) {
      flush();
      items.push({ type: "group", group });
      return;
    }
    run.push({ group, pinned: active || !isCollapsible(group) });
  });
  flush();
  return items;
}
