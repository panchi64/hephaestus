"""Where each tool reaches: only within what it reads, inside the agent's computer, or out
of it.

- ``read`` observes and returns: a file, a search, a page, a calendar.
- ``inside`` changes what the agent's computer holds: files in the mounted folders, a
  command in the conversation's VM, the plan, a draft, a spawned agent. Each turn's file
  changes can be put back, and the VM bounds what a command reaches.
- ``exit`` acts outside it, as the operator, or hands the agent something no later
  approval can take back: a click in a signed-in page, a calendar or mail write, a setting,
  a vault secret, a plugin test with credentials, a new host.

Plan withholds everything but reads, Auto asks before an exit, and Full asks before
nothing (``services/permissions``). An upload over the network is stopped at the VM's
egress gate instead (``services/vm/egress``), since a command can't be classified.

A tool may also stop itself for the operator from inside the call (``ApprovalRequired``),
for a reason only its arguments show: a URL nobody showed the conversation, a write into a
folder the thread may only read. One whose metadata carries :data:`ONCE_KEY` is once-only:
it asks at every level, and no standing grant answers it.

Core's tools are listed here; a feature's are declared on its manifest
(``FeatureManifest.tool_reach``). ``tests/test_exits.py`` pins both against the live
catalog in both directions. An ``external_`` name (the operator's MCP servers) is not
classified: the operator's trust list answers for it (``services/external_tools.py``). Any
other unknown name is treated as an exit.
"""

from __future__ import annotations

from collections.abc import Mapping
from enum import StrEnum

from core.declarations import DeclaredTable


class Reach(StrEnum):
    """How far one tool's act goes."""

    READ = "read"
    INSIDE = "inside"
    EXIT = "exit"


EXTERNAL_PREFIX = "external_"

#: The deferral metadata key of a once-only call, holding why it asks.
ONCE_KEY = "guard"
#: The metadata key a toolset states its own tools' reach under.
REACH_METADATA_KEY = "reach"

_CORE: Mapping[Reach, frozenset[str]] = {
    Reach.READ: frozenset(
        {
            "builtin_ask_user",
            "builtin_now",
            "browse_console_messages",
            "browse_get_text",
            "browse_go_back",
            "browse_go_forward",
            "browse_hover",
            "browse_navigate",
            "browse_network_requests",
            "browse_screenshot",
            "browse_scroll",
            "browse_snapshot",
            "browse_tabs",
            "browse_wait_for",
            "calendar_agenda",
            "calendar_list_calendars",
            "corpus_retrieve",
            "files_file_info",
            "files_find_files",
            "files_list_directory",
            "files_read_file",
            "files_search_files",
            "memory_audit",
            "memory_list",
            "memory_open",
            "memory_recall",
            "plan_read",
            "platform_read",
            "platform_search",
            "plugins_read",
            "plugins_open_window",
            "project_active",
            "project_list",
            "shell_check_command",
            "skills_open",
            "agents_list",
            "agents_models",
            "agents_read",
            "subagent_report",
            "settings_read",
            "tasks_read",
            "web_fetch",
            "web_search",
        }
    ),
    Reach.INSIDE: frozenset(
        {
            "attachments_provision",
            "code_execute",
            "files_create_directory",
            "files_edit_file",
            "files_write_file",
            "memory_consolidate",
            "memory_forget",
            "memory_remember",
            "memory_update",
            "project_open_worktree",
            "plan_enter",
            "plan_submit",
            "agents_discard",
            "agents_merge",
            "agents_message",
            "agents_publish",
            "agents_spawn",
            "agents_stop",
            "agents_write",
            "plugins_write",
            "shell_run_command",
            "shell_start_command",
            "shell_stop_command",
            "skills_create",
            "skills_edit",
            "tasks_update_statuses",
            "tasks_write",
            "view_close",
            "view_show",
        }
    ),
    Reach.EXIT: frozenset(
        {
            "browse_click",
            "browse_execute_js",
            "browse_handle_next_dialog",
            "browse_press_key",
            "browse_select_option",
            "browse_type_text",
            "calendar_create_event",
            "calendar_delete_event",
            "calendar_update_event",
            "code_request_egress",
            "plugins_test",
            "project_keep_repository",
            "project_set_hook",
            "settings_change",
            "vault_get_entry",
            "vault_list_entries",
        }
    ),
}

#: Tools the agent factory adds outside the catalog.
CHASSIS_TOOLS: Mapping[str, Reach] = {"run_code": Reach.READ}

_BY_NAME: DeclaredTable[str, Reach] = DeclaredTable(
    "tool reach",
    {
        **{name: reach for reach, names in _CORE.items() for name in names},
        **CHASSIS_TOOLS,
    },
)

#: What an exit does, for the operator's card: "Auto asked because …".
_EXIT_REASONS: Mapping[str, str] = {
    "browse": "it acts in your signed-in browser",
    "calendar": "it changes your calendar",
    "code": "it widens what the VM may reach",
    "mail": "it acts on your mail server",
    "plugins": "it runs a plugin with your credentials",
    "project": "it changes what your own git runs in this project",
    "routines": "it runs one of your routines now",
    "settings": "it changes your settings",
    "vault": "it reads your vault",
}


def declare_reach(rows: Mapping[str, Reach]) -> None:
    """Classify a feature's own tools (``FeatureManifest.tool_reach``)."""
    _BY_NAME.declare(rows)


def reach_of(name: str) -> Reach | None:
    """The reach of one namespaced tool, or None for an ``external_`` one the trust list
    answers for. Any other unknown name is an exit, the direction that fails closed."""
    found = _BY_NAME.get(name)
    if found is not None:
        return found
    return None if name.startswith(EXTERNAL_PREFIX) else Reach.EXIT


def classified_names() -> dict[Reach, frozenset[str]]:
    """Every classified catalog name, core and declared, by reach (no chassis tools)."""
    grouped: dict[Reach, set[str]] = {reach: set() for reach in Reach}
    for name, reach in _BY_NAME.items():
        if name not in CHASSIS_TOOLS:
            grouped[reach].add(name)
    return {reach: frozenset(names) for reach, names in grouped.items()}


def declared_reach(metadata: Mapping[str, object] | None) -> Reach | None:
    """The reach a toolset states about its own tool, which wins over the name table: it is
    the only answer for a tool composed at run time (a plugin's). Neither a model nor an
    external server writes ``ToolDefinition.metadata``, so the declaration is ours."""
    if not metadata:
        return None
    try:
        return Reach(metadata[REACH_METADATA_KEY])
    except KeyError, ValueError, TypeError:
        return None


def exit_reason(name: str) -> str:
    """Why an exit asks, as a clause after "Auto asked because"."""
    return _EXIT_REASONS.get(name.split("_", 1)[0], "it acts outside your computer")


def is_once(metadata: Mapping[str, object] | None) -> bool:
    """Whether a deferred call's metadata marks it once-only."""
    return bool(metadata and metadata.get(ONCE_KEY))


def once_reason(metadata: Mapping[str, object] | None) -> str | None:
    """Why a once-only call asks, when its metadata says."""
    reason = metadata.get(ONCE_KEY) if metadata else None
    return reason if isinstance(reason, str) and reason else None
