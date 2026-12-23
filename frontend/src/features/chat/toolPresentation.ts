/** How a `category_tool` call (`backend/tools/catalog.py`) reads in the transcript.
 *  The table is display only, never a gate: an unlisted tool, such as an `external_*`
 *  connector, falls back to its category's glyph and a humanized name. */

import { sentenceCase } from "~/lib/format";
import {
  PLUGIN_CATEGORY_ICONS,
  PLUGIN_CATEGORY_PREPARING,
  PLUGIN_TOOLS,
} from "~/plugins/registry";
import type { IconName } from "~/ui";
import type { Frame } from "./frames";
import type { ToolInvocation } from "./model";

export interface ToolPresentation {
  icon: IconName;
  label: string;
}

export interface ToolEntry extends ToolPresentation {
  /** Argument keys in preference order for the row's detail, overriding the generic order. */
  keys?: readonly string[];
  /** `[singular, plural]` for a counted result. */
  noun?: readonly [string, string];
  /** Renders as a terminal; declared here so the fold never tests a tool name. */
  terminal?: true;
  /** The argument holding a program, shown as code and left out of the argument dump. */
  script?: string;
  /** Shown while the model is still writing the call's arguments. */
  preparing?: string;
  /** Work-log outline by what the call does: `diamond` reads context into the model, `out`
   *  is sub-agent traffic, default `square`. */
  frame?: Frame;
}

/** Fallback glyph by category. List every registered category (plugins add theirs). */
export const CATEGORY_ICONS: Record<string, IconName> = {
  ...PLUGIN_CATEGORY_ICONS,
  agents: "agents",
  attachments: "attach",
  browse: "browser",
  builtin: "clock",
  calendar: "calendar",
  code: "code",
  conversations: "chat",
  corpus: "library",
  external: "plug",
  files: "file",
  memory: "database",
  plan: "route",
  project: "layers",
  repo: "branch",
  shell: "terminal",
  skills: "library",
  tasks: "tasks",
  vault: "lock",
  view: "artifact",
  web: "search",
};

const CATEGORY_PREPARING: Record<string, string> = {
  ...PLUGIN_CATEGORY_PREPARING,
  agents: "Briefing a sub-agent",
  attachments: "Preparing an attachment",
  browse: "Preparing a browser action",
  builtin: "Preparing a built-in call",
  calendar: "Preparing a calendar change",
  code: "Writing code",
  conversations: "Preparing a thread lookup",
  corpus: "Composing a corpus query",
  external: "Preparing a connector call",
  files: "Preparing a file operation",
  memory: "Preparing a memory change",
  plan: "Preparing a plan step",
  project: "Preparing a project action",
  repo: "Preparing a repo lookup",
  shell: "Composing a shell command",
  skills: "Preparing a skill change",
  tasks: "Preparing a task update",
  vault: "Preparing a vault request",
  view: "Preparing a view",
  web: "Preparing a web request",
};

const DEFAULT_ICON: IconName = "plug";

const HOST_COMMAND_ENTRY: ToolEntry = {
  icon: "terminal",
  label: "Host command",
  keys: ["explanation", "command"],
  terminal: true,
  preparing: "Composing a host command",
};

export const TOOLS: Record<string, ToolEntry> = {
  // Until the call returns: from then on it is an `AgentLaunchRow`, which follows the agent.
  agents_spawn: {
    icon: "agents",
    label: "Sub-agent",
    keys: ["agent_name", "task"],
    frame: "out",
    preparing: "Briefing a sub-agent",
  },
  agents_message: {
    icon: "chat",
    label: "Message sub-agent",
    keys: ["to", "text"],
    frame: "out",
    preparing: "Writing to a sub-agent",
  },
  agents_list: {
    icon: "agents",
    label: "List sub-agents",
    preparing: "Listing the sub-agents",
  },
  agents_stop: {
    icon: "stop",
    label: "Stop sub-agent",
    keys: ["name"],
    preparing: "Stopping a sub-agent",
  },
  agents_merge: {
    icon: "branch",
    label: "Merge sub-agent's work",
    keys: ["name"],
    preparing: "Merging a sub-agent's work",
  },
  agents_discard: {
    icon: "trash",
    label: "Discard sub-agent's work",
    keys: ["name"],
    preparing: "Discarding a sub-agent's work",
  },
  subagent_report: {
    icon: "inject",
    label: "Report back",
    keys: ["status"],
    frame: "out",
    preparing: "Writing its report",
  },

  browse_navigate: {
    icon: "browser",
    label: "Navigate",
    keys: ["url"],
    preparing: "Choosing a page to open",
  },
  browse_snapshot: {
    icon: "browser",
    label: "Snapshot",
    preparing: "Reading the page structure",
  },
  browse_click: {
    icon: "reticle",
    label: "Click",
    preparing: "Aiming a click",
  },
  browse_type_text: {
    icon: "pen",
    label: "Type",
    preparing: "Composing text to type",
  },
  browse_press_key: {
    icon: "pen",
    label: "Press key",
    preparing: "Picking a key to press",
  },
  browse_select_option: {
    icon: "filter",
    label: "Select option",
    preparing: "Choosing a menu option",
  },
  browse_hover: {
    icon: "reticle",
    label: "Hover",
    preparing: "Aiming a hover",
  },
  browse_wait_for: {
    icon: "clock",
    label: "Wait for",
    preparing: "Setting what to wait for",
  },
  browse_screenshot: {
    icon: "image",
    label: "Screenshot",
    preparing: "Framing a screenshot",
  },
  browse_get_text: {
    icon: "browser",
    label: "Page text",
    preparing: "Choosing text to read",
  },
  browse_scroll: {
    icon: "browser",
    label: "Scroll",
    preparing: "Planning a scroll",
  },
  browse_go_back: {
    icon: "chevron-left",
    label: "Go back",
    preparing: "Heading back a page",
  },
  browse_go_forward: {
    icon: "chevron-right",
    label: "Go forward",
    preparing: "Heading forward a page",
  },
  browse_execute_js: {
    icon: "code",
    label: "Page script",
    keys: ["code", "script"],
    preparing: "Writing a page script",
  },
  browse_tabs: {
    icon: "panel-right",
    label: "Tabs",
    preparing: "Choosing a tab action",
  },
  browse_handle_next_dialog: {
    icon: "warning",
    label: "Handle dialog",
    preparing: "Deciding how to answer a dialog",
  },
  browse_console_messages: {
    icon: "terminal",
    label: "Console",
    preparing: "Asking for the page console",
  },
  browse_network_requests: {
    icon: "activity",
    label: "Network",
    preparing: "Asking for network requests",
  },

  ask_user_question: {
    icon: "chat",
    label: "Asked you",
    preparing: "Phrasing a question for you",
  },

  calendar_agenda: {
    icon: "calendar",
    label: "Agenda",
    keys: ["start"],
    noun: ["event", "events"],
    preparing: "Choosing an agenda range",
  },
  calendar_delete: {
    icon: "calendar",
    label: "Delete event",
    // The approval line names the event; a bare id would only crowd it.
    keys: ["occurrence_start"],
    preparing: "Picking an event to delete",
  },
  calendar_save: {
    icon: "calendar",
    label: "Save event",
    keys: ["title", "event_id"],
    preparing: "Drafting a calendar event",
  },

  shell_run_on_host: HOST_COMMAND_ENTRY,
  code_run_host_command: HOST_COMMAND_ENTRY,

  files_edit_file: {
    icon: "edit",
    label: "Edit",
    preparing: "Writing an edit",
  },
  files_grep: {
    icon: "search",
    label: "Search files",
    keys: ["pattern", "path"],
    noun: ["match", "matches"],
    preparing: "Composing a file search",
  },
  files_list_files: {
    icon: "file",
    label: "List files",
    keys: ["glob", "path"],
    noun: ["file", "files"],
    preparing: "Choosing a folder to list",
  },
  files_read_file: {
    icon: "file",
    label: "Read",
    preparing: "Reading a file",
  },
  files_write_file: {
    icon: "pen",
    label: "Write",
    preparing: "Writing a file",
  },

  memory_recall: {
    icon: "database",
    label: "Recall",
    keys: ["query"],
    frame: "diamond",
    noun: ["memory", "memories"],
    preparing: "Composing a memory query",
  },
  memory_remember: {
    icon: "database",
    label: "Remember",
    keys: ["description", "content"],
    preparing: "Putting a memory into words",
  },
  memory_open: {
    icon: "database",
    label: "Open memory",
    keys: ["id"],
    frame: "diamond",
    preparing: "Picking a memory to open",
  },
  memory_update: {
    icon: "database",
    label: "Update memory",
    keys: ["description", "id"],
    preparing: "Rewording a memory",
  },
  memory_list: {
    icon: "database",
    label: "List memories",
    noun: ["memory", "memories"],
    frame: "diamond",
    preparing: "Listing the memories",
  },
  memory_audit: {
    icon: "database",
    label: "Audit memory",
    noun: ["group", "groups"],
    frame: "diamond",
    preparing: "Setting up a memory audit",
  },
  memory_forget: {
    icon: "database",
    label: "Forget memory",
    keys: ["id"],
    preparing: "Picking a memory to forget",
  },
  memory_consolidate: {
    icon: "database",
    label: "Merge memories",
    keys: ["description", "keep"],
    preparing: "Merging memories into one",
  },

  tasks_write: {
    icon: "tasks",
    label: "Write tasks",
    preparing: "Writing the task list",
  },
  plan_enter: {
    icon: "route",
    label: "Enter plan mode",
    preparing: "Entering plan mode",
  },
  plan_submit: {
    icon: "route",
    label: "Submit plan",
    preparing: "Writing up the plan",
  },

  platform_read: {
    icon: "library",
    label: "Read",
    keys: ["ref"],
    preparing: "Choosing a platform item to read",
  },
  platform_search: {
    icon: "search",
    label: "Search platform",
    keys: ["query"],
    noun: ["hit", "hits"],
    preparing: "Composing a platform search",
  },

  project_commit: {
    icon: "branch",
    label: "Committed",
    keys: ["message"],
    preparing: "Writing a commit",
  },
  project_open_worktree: {
    icon: "branch",
    label: "Opened a worktree",
    preparing: "Naming a new worktree",
  },
  repo_inventory_agent_context: {
    icon: "branch",
    label: "Repo context",
    frame: "diamond",
    preparing: "Asking for repo context",
  },

  // A harness tool with no category. No detail key, so the narration leads.
  run_code: {
    icon: "code",
    label: "Script",
    keys: [],
    script: "code",
    preparing: "Writing a script",
  },

  // A harness tool for loading deferred tool groups; `search` is not a category, so it
  // gets a glyph no family uses.
  search_tools: {
    icon: "grid",
    label: "Loading tools",
    keys: ["queries"],
    frame: "diamond",
    noun: ["tool", "tools"],
    preparing: "Asking for more tools",
  },

  settings_read: {
    icon: "settings",
    label: "Settings",
    preparing: "Reading the settings",
  },
  settings_change: {
    icon: "settings",
    label: "Change settings",
    preparing: "Writing a settings change",
  },

  shell_check_command: {
    icon: "terminal",
    label: "Check process",
    preparing: "Checking on a process",
  },
  shell_run_command: {
    icon: "terminal",
    label: "Shell",
    keys: ["command"],
    terminal: true,
    preparing: "Composing a shell command",
  },
  shell_request_egress: {
    icon: "globe",
    label: "Ask for network",
    keys: ["domains"],
    preparing: "Naming the hosts to reach",
  },
  // Not a terminal: its result is only a process handle, so there is no output to show.
  shell_start_command: {
    icon: "terminal",
    label: "Start process",
    keys: ["command"],
    preparing: "Composing a background command",
  },
  shell_stop_command: {
    icon: "stop",
    label: "Stop process",
    preparing: "Stopping a process",
  },

  skills_create: {
    icon: "library",
    label: "New skill",
    keys: ["name"],
    preparing: "Writing a new skill",
  },
  skills_edit: {
    icon: "library",
    label: "Edit skill",
    keys: ["name", "explanation"],
    preparing: "Revising a skill",
  },
  skills_open: {
    icon: "library",
    label: "Open skill",
    keys: ["name"],
    frame: "diamond",
    preparing: "Picking a skill to open",
  },
  load_capability: {
    icon: "library",
    label: "Load skill",
    keys: ["id"],
    frame: "diamond",
    preparing: "Picking a skill to load",
  },

  vault_get: {
    icon: "key",
    label: "Vault",
    keys: ["entry_id", "reason"],
    noun: ["entry", "entries"],
    preparing: "Asking for a secret",
  },

  view_show: {
    icon: "artifact",
    label: "Show view",
    keys: ["title", "file", "path"],
    preparing: "Setting up a view",
  },

  web_fetch: {
    icon: "globe",
    label: "Fetch",
    keys: ["url"],
    preparing: "Choosing a page to fetch",
  },
  web_search: {
    icon: "search",
    label: "Web search",
    keys: ["query"],
    noun: ["result", "results"],
    preparing: "Composing a web search",
  },
  ...PLUGIN_TOOLS,
};

/** The name's category, or `""`. Guarded because `slice(0, -1)` would read `views` as
 *  the `view` category. */
export function categoryOf(name: string): string {
  const cut = name.indexOf("_");
  return cut === -1 ? "" : name.slice(0, cut);
}

/** `files_read_file` → `Read file`. Drops only a known category prefix. */
function humanize(name: string): string {
  const category = categoryOf(name);
  const bare = Object.hasOwn(CATEGORY_ICONS, category)
    ? name.slice(category.length + 1)
    : name;
  // Fall back to the full name: `files_` has nothing left after the prefix.
  return sentenceCase(bare, name);
}

/** Own keys only: the model picks the name, and `constructor` or `toString_x` must not
 *  resolve to an `Object.prototype` member. */
export function toolEntry(name: string): ToolEntry {
  if (Object.hasOwn(TOOLS, name)) return TOOLS[name];
  const category = categoryOf(name);
  return {
    icon: Object.hasOwn(CATEGORY_ICONS, category)
      ? CATEGORY_ICONS[category]
      : DEFAULT_ICON,
    label: humanize(name),
  };
}

/** The tool's own phrase, else its category's, else its label. */
export function preparingPhrase(name: string): string {
  const own = toolEntry(name).preparing;
  if (own) return own;
  const category = categoryOf(name);
  if (Object.hasOwn(CATEGORY_PREPARING, category))
    return CATEGORY_PREPARING[category];
  return `Preparing ${toolEntry(name).label.toLowerCase()}`;
}

/** Asked by both the live fold and the cold mapper, so a reload renders the same card. */
export function isTerminalTool(name: string): boolean {
  return toolEntry(name).terminal === true;
}

export function toolPresentation(name: string): ToolPresentation {
  const { icon, label } = toolEntry(name);
  return { icon, label };
}

/** A call as one line, e.g. "Read · backend/app.py". */
export function toolRowLabel(tool: ToolInvocation): string {
  const { label } = toolEntry(tool.name);
  const detail = tool.detail ?? tool.args;
  return detail ? `${label} · ${detail}` : label;
}
