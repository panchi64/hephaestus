"""The model-facing text of the harness tools this catalog offers.

``pydantic_ai_harness`` writes one-line docstrings for a generic workspace. These replace
them with what the tool does here: where it runs, what the operator sees, the limits a
call meets and how to work past them. Our own tools carry the same kind of text in their
docstrings. ``tools/describe.py`` applies both maps, so the agent and the settings catalog
read the same words.
"""

from __future__ import annotations

from collections.abc import Mapping

from .limits import READ_PAGE_CHARS, SHELL_MAX_OUTPUT_CHARS, SHELL_TIMEOUT_S

_PATHS = (
    "`~/projects/<name>/…`, `~/worktrees/<name>/…`, `~/session/…`, or relative to this "
    + "conversation's own folder."
)

TOOL_TEXT: Mapping[str, str] = {
    "shell_run_command": f"""\
Runs a shell command in your computer, a Linux VM, and returns its output and exit code.

Your projects and worktrees are mounted live: a file you change here is the operator's \
file, and they see it in their editor as it lands. Their edits reach the files here as \
they land, though a file watcher in the VM (a dev server, a test runner) can miss them; \
one that polls sees them. These folders are \
case-insensitive, like the operator's Mac: `Readme.md` and `README.md` are one file. \
The working directory carries over between the commands of a turn, so `cd` into a \
project once. Environment variables and shell state do not; set them in the same \
command.

Use it for anything a terminal does: tests and builds, git, installing packages (`pip \
install`, `npm install`, `uv add`; system packages through `sudo apt-install <name>`, \
which takes package names alone), formatting, inspecting processes, one-off scripts. \
A file read or written here is invisible to the file tools: `files_edit_file` takes a \
read through `files_read_file`, and the operator sees a diff for the file tools' edits.

- Chain dependent steps with `&&`. Independent commands can go out as parallel calls.
- A command is stopped after `timeout` seconds (default {SHELL_TIMEOUT_S:.0f}). For \
anything that keeps running (a dev server, a watcher, a long build), use \
`shell_start_command`.
- Output past {SHELL_MAX_OUTPUT_CHARS:,} characters keeps its tail. A long result is saved \
to a file under `~/session/tool-output`, and you get its start, its end and the path.
- The network reaches package registries and source hosts, for reading, over web ports \
(80 and 443). Sending data out (a git push, publishing a package, a form post) and any \
other host stop for the operator's approval: ask with `shell_request_egress`. HTTPS passes \
through the VM's own certificate authority, which the system trust store holds, so a \
client that ships its own roots must be pointed at that store.""",
    "shell_start_command": """\
Starts a command in the background and returns its id at once.

Use it for dev servers, watchers, long builds and test suites you want to keep working \
beside. Read its output with `shell_check_command` and end it with `shell_stop_command`, \
which also removes its logs. A server you start can be shown to the operator with \
`view_show`. Background commands end when the VM is reclaimed after a long idle stretch.

Its finish is announced to you on its own, with the exit code, so carry on with other \
work. In the operator's thread you can end your turn and be woken; a sub-agent hears of \
it while its turn lasts. For its first two hours a command keeps its VM from idling out, \
and if the VM ends in that time you are told, and woken too.""",
    "shell_check_command": f"""\
Returns a background command's status, its exit code once it has one, and the last \
{SHELL_MAX_OUTPUT_CHARS:,} characters of its output.

A finish is announced on its own, so check when you want the output. A wait for a \
specific line is one `until` loop in `shell_run_command`.""",
    "shell_stop_command": """\
Stops a background command started with `shell_start_command`, and everything it \
spawned, and returns its final output.""",
    "files_read_file": f"""\
Reads a file and returns it with line numbers and its hash. Images and PDFs come back as \
content you can see.

- Read a file before you change it: an edit or a rewrite of a file you haven't read in \
this conversation, or that changed since you read it, is refused.
- One call returns a page of at most {READ_PAGE_CHARS:,} characters. For more, pass \
`offset` (the first line to read, counting from 1) and `limit`; the result says where to continue.
- Read several files at once with parallel calls.
- Paths: {_PATHS}""",
    "files_edit_file": """\
Replaces exact text in a file. Each `old_text` must occur exactly once: include enough \
surrounding lines to make it unique. The operator sees each edit as a diff, and the file \
updates live in their editor.

- Pass one `old_text`/`new_text` pair, or several as `replacements`, applied in order; \
the file is written once all of them match.
- Copy indentation exactly as it follows the line-number prefix, and leave the prefix out.
- Prefer several small precise edits to rewriting a file.
- Refused if you haven't read the file in this conversation, or if it changed since you \
read it (the operator may be editing it, or a command of yours rewrote it). Read it \
again, then edit.""",
    "files_write_file": """\
Creates a file, or replaces an existing one entirely. Parent folders are created as \
needed.

Replacing an existing file takes a read of it in this conversation, with the file \
unchanged since. Use `files_edit_file` to change part of a file. Documentation or \
summary files nobody asked for belong in your reply instead.""",
    "files_grep": """\
Searches file contents with ripgrep and returns matching lines as `path:line:text`. \
Respects `.gitignore` and skips hidden files unless `path` or `glob` names them.

Use it to find where something is defined or used before reading files. `pattern` is a \
regular expression (`literal=true` for a fixed string). Narrow with `path`, `glob` \
(`*.ts`, `src/**/*.py`) or `file_type` (`py`, `ts`); `context` adds lines around each \
match. A capped result says so; narrow the search rather than reading more.""",
    "files_list_files": """\
Lists files under a folder, recursively, optionally filtered by `glob` \
(`**/*.test.ts`), respecting `.gitignore`. Use it to find files by name or to see a \
project's layout. For content, use `files_grep`.""",
}

_ACTS_AS_OPERATOR = "Acts as the operator in their signed-in browser, so it asks them first."

#: Sentences put ahead of a tool's own description: what this platform adds to a harness
#: tool whose text is otherwise the library's.
TOOL_LEAD: Mapping[str, str] = {
    "browse_navigate": (
        "The browser is the operator's, signed in. An address the operator, a search or an "
        "opened page didn't give you asks them first."
    ),
    **{
        f"browse_{name}": _ACTS_AS_OPERATOR
        for name in (
            "click",
            "type_text",
            "press_key",
            "select_option",
            "execute_js",
            "handle_next_dialog",
        )
    },
}

ARG_TEXT: Mapping[str, Mapping[str, str]] = {
    "shell_run_command": {
        "command": "The command, as you would type it in a terminal.",
        "timeout": f"Seconds before the command is stopped. Default {SHELL_TIMEOUT_S:.0f}.",
    },
    **{
        f"files_{tool}": {"path": f"Paths: {_PATHS}"}
        for tool in ("read_file", "write_file", "edit_file", "grep", "list_files")
    },
}
