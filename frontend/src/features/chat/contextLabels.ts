/** The glyph and words for a context contributor's backend slug, shared by the context
 *  gauge and the work log so one block has one name. */

import { sentenceCase } from "~/lib/format";
import type { IconName } from "~/ui";

/** The few slugs whose de-slugged form would be wrong or unhelpful. */
const LABELS: Record<string, string> = {
  base: "Base prompt",
  external: "MCP & connectors",
  repo: "Project instructions",
  skill_catalog: "Skills",
  tasks: "Task list",
  date: "Today's date",
  workspace_posture: "Project posture",
  agent_brief: "Agent brief",
  level: "Permission posture",
  dormant: "Dormant tools",
  delegate: "Delegates",
};

/** A backend slug as a row label: an override if it has one, else its own words
 *  (`tool_results` → "Tool results"). */
export function segmentLabel(id: string): string {
  return LABELS[id] ?? sentenceCase(id);
}

/** One glyph for every injection row, so none reads as a tool call. */
export const INJECTION_ICON: IconName = "inject";
