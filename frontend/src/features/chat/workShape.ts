/** What a folded run of work amounts to: its last step and how many it holds. */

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

export interface WorkShape {
  /** The run's most recent step. Undefined only for a run with nothing in it. */
  latest?: WorkStep;
  /** The block `latest` was read off. The row keys its reveal on this, so a new step
   *  replays the arrival and a re-render of the same one does not. */
  latestId?: string;
  /** How many rows expanding would reveal, one per group. */
  steps: number;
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
): { value: T; id: string } | undefined {
  for (let g = groups.length - 1; g >= 0; g--) {
    const blocks = groups[g].blocks;
    for (let b = blocks.length - 1; b >= 0; b--) {
      const value = pick(blocks[b]);
      if (value !== undefined) return { value, id: blocks[b].id };
    }
  }
  return undefined;
}

/** Asked of the whole run, where the shape is asked of the fold, and past steps that gave no
 *  reason, so the header doesn't blank while the model thinks. */
export function latestReason(groups: BlockGroup[]): string | undefined {
  return lastOf(groups, reasonOf)?.value;
}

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

/** Every step of a run as a mark. A failure stands only where the run ended on it, and a call
 *  cut off with its turn (`live` false) is not still going. */
export function workTicks(groups: BlockGroup[], live: boolean): WorkTick[] {
  const steps = groups.flatMap(({ kind, blocks }) => {
    // Injected context is no step the model took, and is gone once the turn settles.
    if (kind === "context") return [];
    const found = blocks.flatMap((block) => {
      const step = stepOf(block);
      return step ? [{ step, unfinished: isUnfinished(block) }] : [];
    });
    return found.length > 0 ? [found] : [];
  });
  return steps.map((found, i): WorkTick => {
    const last = found[found.length - 1].step;
    const unfinished = found.find((each) => each.unfinished)?.step;
    const broken = found.findLast(({ step }) => step.failed)?.step;
    const failure = broken ? { failed: true as const } : {};
    if (unfinished)
      return live
        ? { state: "live", label: stepName(unfinished), ...failure }
        : {
            state: "passed",
            label: `${stepName(unfinished)} · stopped`,
            ...failure,
          };
    if (!broken) return { state: "done", label: stepName(last) };
    return {
      state: last.failed && i === steps.length - 1 ? "failed" : "passed",
      label: `${stepName(broken)} · failed`,
      ...failure,
    };
  });
}

/** What `workTicks` shows, in words. */
export function workTicksLabel(ticks: WorkTick[]): string {
  const failed = ticks.filter((tick) => tick.failed).length;
  const steps = plural(ticks.length, "step");
  return failed > 0 ? `${steps}, ${failed} failed` : steps;
}

/** The latest step and the fold's size. A failure the run went on from is routine, so the
 *  fold's one row keeps quiet about it. One it ended on is marked, or it reads as done. */
export function workShape(groups: BlockGroup[]): WorkShape {
  const last = lastOf(groups, stepOf);
  return last
    ? { latest: last.value, latestId: last.id, steps: groups.length }
    : { steps: groups.length };
}
