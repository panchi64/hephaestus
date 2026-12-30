/** What a stretch of work amounts to: its latest step, its reason, and a mark per step. */

import { plural } from "~/lib/format";
import type { IconName, Tick } from "~/ui";
import { INJECTION_ICON, segmentLabel } from "./contextLabels";
import { toolEntry } from "./toolPresentation";
import { isLiveStatus, type AssistantBlock } from "./model";
import type { BlockGroup } from "./blocks";

/** The glyph for reasoning, which no tool category uses. */
export const THINK_ICON: IconName = "cpu";

/** One piece of work, in the anatomy its own card uses: `glyph · Label · what it was
 *  about`. */
export interface WorkStep {
  icon: IconName;
  /** The kind, in the interface's voice: "Read", "Web search", "Reasoning". */
  label: string;
  /** What it was about — a path, a query, a command. Absent when the call carried nothing
   *  salient. */
  detail?: string;
  /** The handle of the sub-agent it was about, named in place of `detail`. */
  agent?: string;
  /** It ended in an error. */
  failed?: true;
}

const failure = (failed: boolean): Pick<WorkStep, "failed"> =>
  failed ? { failed: true } : {};

/** One block as a step, or `undefined` for a kind that is not work the log reports. */
function stepOf(block: AssistantBlock): WorkStep | undefined {
  switch (block.kind) {
    case "thinking":
      return { icon: THINK_ICON, label: "Reasoning" };
    case "tool": {
      const { icon, label } = toolEntry(block.tool.name);
      // Not the narration, which the header above it already leads with.
      const { detail, agent, status, denied, revised } = block.tool;
      // The operator's own refusal is an error on the wire.
      const failed = status === "error" && !denied && !revised;
      return { icon, label, detail, agent, ...failure(failed) };
    }
    case "host_command": {
      const { icon, label } = toolEntry(block.command.name);
      const { command, phase } = block.command;
      return { icon, label, detail: command, ...failure(phase === "error") };
    }
    case "context":
      return {
        icon: INJECTION_ICON,
        label: segmentLabel(block.injection.contributor),
        detail: "injected",
      };
    default:
      return undefined;
  }
}

/** Why a block was run, in the model's words, or `undefined` for a kind that gives no
 *  reason. */
function reasonOf(block: AssistantBlock): string | undefined {
  switch (block.kind) {
    case "tool":
      return block.tool.narration;
    case "host_command":
      return block.command.explanation;
    default:
      return undefined;
  }
}

/** The last block in a run that `pick` answers for. */
function lastOf<T>(
  groups: BlockGroup[],
  pick: (block: AssistantBlock) => T | undefined,
): T | undefined {
  for (let g = groups.length - 1; g >= 0; g--) {
    const blocks = groups[g].blocks;
    for (let b = blocks.length - 1; b >= 0; b--) {
      const value = pick(blocks[b]);
      if (value !== undefined) return value;
    }
  }
  return undefined;
}

/** Reads past steps that gave no reason, so it doesn't blank while the model thinks. */
export const latestReason = (groups: BlockGroup[]): string | undefined =>
  lastOf(groups, reasonOf);

/** A step still going, or parked on the operator. */
function isUnfinished(block: AssistantBlock): boolean {
  if (block.kind === "tool") return isLiveStatus(block.tool.status);
  return (
    block.kind === "host_command" &&
    (block.command.phase === "running" || block.command.phase === "pending")
  );
}

export interface WorkTick extends Tick {
  /** Something in the step ended in an error, whether or not the run got past it. */
  failed?: true;
}

const stepName = ({ label, agent, detail }: WorkStep): string => {
  const what = agent ?? detail;
  return what ? `${label} · ${what}` : label;
};

/** What is known of a turn's progress beyond its blocks. */
export interface Progress {
  live: boolean;
  /** The reasoning still arriving, which its block doesn't say of itself. */
  thinkingId?: string;
}

interface FoundStep {
  id: string;
  step: WorkStep;
  unfinished: boolean;
}

/** A group's steps. Injected context is none: the model didn't take it, and it is gone once
 *  the turn settles. */
const stepsIn = (group: BlockGroup, progress: Progress): FoundStep[] =>
  group.kind === "context"
    ? []
    : group.blocks.flatMap((block) => {
        const step = stepOf(block);
        const { id } = block;
        const unfinished = isUnfinished(block) || id === progress.thinkingId;
        return step ? [{ id, step, unfinished }] : [];
      });

/** The steps going on right now. */
export const liveSteps = (
  groups: BlockGroup[],
  progress: Progress,
): { id: string; step: WorkStep }[] =>
  progress.live
    ? groups
        .flatMap((group) => stepsIn(group, progress))
        .filter(({ unfinished }) => unfinished)
    : [];

/** Every step of a turn as a mark, with a gap before each stretch but the first. A failure
 *  stands only where the turn ended on it, and a call cut off with its turn is not going. */
export function workTicks(
  stretches: BlockGroup[][],
  progress: Progress,
): WorkTick[] {
  const steps = stretches.flatMap((groups) =>
    groups
      .map((group) => stepsIn(group, progress))
      .filter((found) => found.length > 0)
      .map((found, i) => ({ found, starts: i === 0 })),
  );
  return steps.map(({ found, starts }, i): WorkTick => {
    const last = found[found.length - 1].step;
    const unfinished = found.find((each) => each.unfinished)?.step;
    const broken = found.findLast(({ step }) => step.failed)?.step;
    const more = {
      ...(broken ? { failed: true as const } : {}),
      ...(starts && i > 0 ? { gap: true as const } : {}),
    };
    if (unfinished)
      return progress.live
        ? { state: "live", label: stepName(unfinished), ...more }
        : {
            state: "passed",
            label: `${stepName(unfinished)} · stopped`,
            ...more,
          };
    if (!broken) return { state: "done", label: stepName(last), ...more };
    return {
      state: last.failed && i === steps.length - 1 ? "failed" : "passed",
      label: `${stepName(broken)} · failed`,
      ...more,
    };
  });
}

/** Neighbouring marks joined until no more than `limit` are left. One that stands for several
 *  keeps the state among them that matters most. */
export function mergeTicks(ticks: WorkTick[], limit: number): WorkTick[] {
  if (ticks.length <= limit) return ticks;
  const size = Math.ceil(ticks.length / Math.max(1, limit));
  const out: WorkTick[] = [];
  for (let from = 0; from < ticks.length; from += size) {
    const run = ticks.slice(from, from + size);
    const state =
      (["live", "failed", "passed"] as const).find((each) =>
        run.some((tick) => tick.state === each),
      ) ?? "done";
    out.push(
      run.length === 1
        ? run[0]
        : {
            state,
            label: workTicksLabel(run),
            ...(run.some((tick) => tick.failed) ? { failed: true } : {}),
          },
    );
  }
  return out;
}

/** A vertical mark and the space under it, and the extra space between two stretches, in px:
 *  `TickStrip`'s own. */
const MARK_PX = 6;
const GAP_PX = 6;

/** The marks of a turn, closed up and then joined where they would stand taller than
 *  `height`. */
export function fitTicks(ticks: WorkTick[], height: number): WorkTick[] {
  const gaps = ticks.filter((tick) => tick.gap).length;
  if (ticks.length * MARK_PX + gaps * GAP_PX <= height) return ticks;
  return mergeTicks(ticks, Math.floor(height / MARK_PX)).map((tick) => ({
    ...tick,
    gap: undefined,
  }));
}

/** What `workTicks` shows, in words. */
export function workTicksLabel(ticks: WorkTick[]): string {
  const failed = ticks.filter((tick) => tick.failed).length;
  const steps = plural(ticks.length, "step");
  return failed > 0 ? `${steps}, ${failed} failed` : steps;
}

/** Undefined only for a run with nothing in it. */
export const latestStep = (groups: BlockGroup[]): WorkStep | undefined =>
  lastOf(groups, stepOf);
