/** What a folded run of work amounts to: the last thing it did, since that has a noun in
 *  it where a count of steps doesn't, and how many steps it holds. */

import type { IconName } from "~/ui";
import { INJECTION_ICON, segmentLabel } from "./contextLabels";
import { toolEntry } from "./toolPresentation";
import type { AssistantBlock } from "./model";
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

/** One block as a step, or `undefined` for a kind that is not work the log reports. */
function stepOf(block: AssistantBlock): WorkStep | undefined {
  switch (block.kind) {
    case "thinking":
      return { icon: THINK_ICON, label: "Reasoning" };
    case "tool": {
      const { icon, label } = toolEntry(block.tool.name);
      // Not the narration, which the header above it already leads with.
      const { detail, agent } = block.tool;
      return { icon, label, detail, agent };
    }
    case "host_command": {
      const { icon, label } = toolEntry(block.command.name);
      return { icon, label, detail: block.command.command };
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

/** The run's most recent reason, which the collapsed header leads with. Asked of the whole
 *  run, where the shape is asked of the fold, and past steps that gave none, so the header
 *  doesn't blank while the model thinks. */
export function latestReason(groups: BlockGroup[]): string | undefined {
  return lastOf(groups, reasonOf)?.value;
}

/** The latest step and the fold's size. No failure count: ordinary failures are routine,
 *  and the fold keeps them quiet. */
export function workShape(groups: BlockGroup[]): WorkShape {
  const last = lastOf(groups, stepOf);
  return last
    ? { latest: last.value, latestId: last.id, steps: groups.length }
    : { steps: groups.length };
}
