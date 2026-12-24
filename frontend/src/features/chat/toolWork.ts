/** Which kind of work a tool call is, for the pattern beside a live turn's words. */

import { PLUGIN_CATEGORY_WORK, PLUGIN_TOOL_WORK } from "~/plugins/registry";
import type { WorkKind } from "~/ui";
import { categoryOf } from "./toolPresentation";

/** What most of a category's tools do. List every registered category (plugins add theirs). */
export const CATEGORY_WORK: Record<string, WorkKind> = {
  ...PLUGIN_CATEGORY_WORK,
  agents: "send",
  attachments: "read",
  browse: "run",
  builtin: "run",
  calendar: "read",
  code: "run",
  conversations: "read",
  corpus: "search",
  external: "run",
  files: "read",
  memory: "read",
  plan: "write",
  project: "run",
  repo: "read",
  shell: "run",
  skills: "read",
  tasks: "write",
  vault: "read",
  view: "write",
  web: "read",
};

/** The tools that differ from their category, or have none. */
export const TOOL_WORK: Record<string, WorkKind> = {
  ...PLUGIN_TOOL_WORK,
  agents_discard: "run",
  agents_list: "read",
  agents_merge: "run",
  agents_stop: "run",
  subagent_report: "send",
  browse_get_text: "read",
  browse_navigate: "read",
  browse_screenshot: "read",
  browse_snapshot: "read",
  calendar_delete: "write",
  calendar_save: "write",
  files_edit_file: "write",
  files_grep: "search",
  files_write_file: "write",
  load_capability: "read",
  memory_consolidate: "write",
  memory_forget: "write",
  memory_recall: "search",
  memory_remember: "write",
  memory_update: "write",
  platform_read: "read",
  platform_search: "search",
  search_tools: "search",
  settings_change: "write",
  settings_read: "read",
  skills_create: "write",
  skills_edit: "write",
  web_search: "search",
};

/** A tool nothing here knows, such as a connector's, counts as running something. */
export function workOf(name: string): WorkKind {
  if (Object.hasOwn(TOOL_WORK, name)) return TOOL_WORK[name];
  const category = categoryOf(name);
  return Object.hasOwn(CATEGORY_WORK, category)
    ? CATEGORY_WORK[category]
    : "run";
}
