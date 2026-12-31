"""A conversation's home whose commands run on the host, at the home's own paths.

A test lays the home out under one host folder (``<root>/session``,
``<root>/projects/<slug>``); a command sees `/home/agent` paths, as the guest does.
"""

from __future__ import annotations

import asyncio
import re
from collections.abc import Mapping
from pathlib import Path
from typing import override

from pydantic_ai.workspaces import CommandResult, WorkspaceCommand

from services.home.paths import HOME
from services.home.table import RunHome
from services.home.workspace import HomeWorkspace
from tools.descriptions import TOOL_TEXT


def described_wait(command_id: str, text: str | None = None) -> str:
    """The line the agent is told to wait for a background command's end with, or for
    ``text`` in its output."""
    told: list[str] = re.findall(r"`(while grep .*?; done)`", TOOL_TEXT["shell_start_command"])
    for_end, for_text = told
    line = for_end if text is None else for_text.replace("<text>", text)
    return line.replace("<id>", command_id)


class HostHomeWorkspace(HomeWorkspace):
    """Runs each command on the host, with `/home/agent` rewritten to ``root`` in the
    command and, for a script, back again in what `pwd` prints."""

    def __init__(self, home: RunHome, root: Path) -> None:
        async def resolve() -> RunHome:
            return home

        async def no_egress() -> None:
            return None

        super().__init__(home.key, resolve, no_egress, None)
        self._root: str = str(root.resolve())

    @override
    async def run(
        self,
        command: WorkspaceCommand,
        *,
        shell: bool = False,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> CommandResult:
        if isinstance(command, str):
            pwd = f'pwd() {{ command pwd | sed "s#^{self._root}#{HOME}#"; }}\n'
            argv = ["sh", "-c", pwd + command.replace(HOME, self._root)]
        else:
            argv = [arg.replace(HOME, self._root) for arg in command]
        proc = await asyncio.create_subprocess_exec(
            *argv,
            cwd=self._root,
            env=dict(env) if env is not None else None,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        out, err = await asyncio.wait_for(proc.communicate(), timeout)
        return CommandResult(
            exit_code=proc.returncode or 0,
            stdout=out.decode().replace(self._root, HOME),
            stderr=err.decode(),
        )
