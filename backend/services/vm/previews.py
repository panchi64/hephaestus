"""Each conversation's live preview: a dev server in its machine, published to the host.

One preview per conversation. Many dev servers listen on loopback only, which a published
port cannot reach, so ``portfwd.py`` relays the machine's network address to the server's
port. A machine that is reaped or restarted takes its preview with it; the token then
reads as stopped. The server gets its preview path as ``PREVIEW_BASE``, and as each
``{base}`` in its argv, which also has the proxy keep that prefix on what it forwards.
"""

from __future__ import annotations

import secrets
import shlex

import smol

from core import net

from .egress import EgressRules
from .errors import VMError
from .guest import AGENT_ENV, GUEST_USER
from .machines import ConversationMachines
from .preview import BASE_PLACEHOLDER, PreviewHandle, preview_path
from .preview_tokens import PreviewTokens
from .spec import MachineSpec

#: The relay's port in the machine, which is the one published.
_RELAY_PORT = 47100
_RUN = "/tmp/hephaestus-preview"
_LOG_TAIL_BYTES = 4000
_EXEC_TIMEOUT_S = 30.0


class Previews:
    def __init__(self, machines: ConversationMachines, *, startup_timeout_s: float) -> None:
        self._machines: ConversationMachines = machines
        self._startup_timeout_s: float = startup_timeout_s
        self._tokens: PreviewTokens = PreviewTokens()
        self._live: dict[str, PreviewHandle] = {}
        machines.on_end(self._ended)

    async def start(
        self,
        key: str,
        spec: MachineSpec,
        *,
        working_dir: str,
        command: list[str],
        port: int,
        rules: EgressRules | None = None,
    ) -> PreviewHandle:
        """Run ``command`` in the conversation's machine, replacing its preview, and wait
        until it answers. Raises :class:`VMError` when it exits without serving."""
        async with self._machines.use(key, spec, working_dir=working_dir, rules=rules):
            machine = self._machines.machine(key)
            if machine is None:
                raise VMError("the conversation's machine is gone")
            await self._stop_server(machine)
            self._tokens.drop(key)
            _ = self._live.pop(key, None)
            token = secrets.token_urlsafe(32)
            base = preview_path(token)
            based = any(BASE_PLACEHOLDER in arg for arg in command)
            command = [arg.replace(BASE_PLACEHOLDER, base) for arg in command]
            launch = (
                f"mkdir -p {_RUN} && cd {shlex.quote(working_dir)} && "
                + f"(PREVIEW_BASE={shlex.quote(base)} setsid {shlex.join(command)} "
                + f"> {_RUN}/server.log 2>&1 < /dev/null & "
                + f"echo $! > {_RUN}/server.pid) && "
                + f"(setsid python3 /opt/hephaestus/portfwd.py {_RELAY_PORT} {port} "
                + f"> {_RUN}/relay.log 2>&1 < /dev/null & echo $! > {_RUN}/relay.pid)"
            )
            _ = await _sh(machine, launch)
            host_port = await self._published(machine)
            serving = await net.await_http_ready(
                f"http://127.0.0.1:{host_port}{base if based else '/'}", self._startup_timeout_s
            )
            if not serving and not await _alive(machine):
                log = (await _sh(machine, f"tail -c {_LOG_TAIL_BYTES} {_RUN}/server.log")).strip()
                detail = "the preview server exited without serving a request"
                raise VMError(detail + (f"\n--- server logs ---\n{log}" if log else ""))
            handle = PreviewHandle(
                token=token,
                host_port=host_port,
                server_port=port,
                command=tuple(command),
                based=based,
            )
            self._tokens.index(handle.token, key)
            self._live[key] = handle
            return handle

    def resolve(self, token: str) -> PreviewHandle | None:
        """The running preview a proxy request names, or None. Viewing keeps it from the
        idle reaper."""
        key = self._tokens.owner(token)
        handle = self._live.get(key) if key is not None else None
        if key is None or handle is None or handle.token != token:
            return None
        self._machines.touch(key)
        return handle

    def workspace_of(self, token: str) -> str | None:
        """The workspace key the preview behind ``token`` was started in."""
        return self._tokens.owner(token)

    def status(self, token: str) -> str:
        """``running``, ``stopped`` (torn down without being closed) or ``unknown``."""
        key = self._tokens.owner(token)
        handle = self._live.get(key) if key is not None else None
        if handle is not None and handle.token == token:
            return "running"
        return "stopped" if self._tokens.was_stopped(token) else "unknown"

    async def stop(self, key: str) -> None:
        self._tokens.drop(key)
        if self._live.pop(key, None) is None:
            return
        machine = self._machines.machine(key)
        if machine is not None:
            await self._stop_server(machine)

    def _ended(self, key: str) -> None:
        handle = self._live.pop(key, None)
        if handle is not None:
            self._tokens.tombstone(handle.token)
            self._tokens.drop(key)

    async def _published(self, machine: smol.AsyncMachine) -> int:
        try:
            ports = await machine.ports()
            host = next((p.host for p in ports if p.guest == _RELAY_PORT), None)
            if host is None:
                host = (await machine.publish(_RELAY_PORT)).host
        except smol.SmolError as exc:
            raise VMError(f"could not publish the preview: {exc}") from exc
        if host is None:
            raise VMError("the preview was published without a host port")
        return host

    async def _stop_server(self, machine: smol.AsyncMachine) -> None:
        _ = await _sh(
            machine,
            f'for p in {_RUN}/server.pid {_RUN}/relay.pid; do [ -f "$p" ] && '
            + 'kill -TERM -- -"$(cat "$p")" 2>/dev/null; rm -f "$p"; done; true',
        )


async def _alive(machine: smol.AsyncMachine) -> bool:
    return (await _sh(machine, f'kill -0 "$(cat {_RUN}/server.pid)" 2>/dev/null && echo up')) != ""


async def _sh(machine: smol.AsyncMachine, command: str) -> str:
    # As the agent, like its shell: a preview it started is one it can see and stop.
    try:
        options = smol.ExecOptions(timeout=_EXEC_TIMEOUT_S, user=GUEST_USER, env=dict(AGENT_ENV))
        result = await machine.exec(["sh", "-c", command], options)
    except smol.SmolError as exc:
        raise VMError(f"the conversation's machine did not answer: {exc}") from exc
    return result.stdout
