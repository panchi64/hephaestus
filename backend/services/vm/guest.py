"""The account agent commands run as in a conversation machine, and what it trusts.

Commands run as ``agent``, an account made at boot with the uid and gid of the host user
who owns the mounted folders, so a file in a mount has the same owner on both sides and
tools that check ownership (git's ``safe.directory``) accept it. It has no root; ``sudo
apt-install <name>`` installs system packages (``vm/apt-install``).

The egress gate's CA (``services/vm/egress``) joins the system trust store at boot, and
the environment points the tools that bring their own roots at that store.
"""

from __future__ import annotations

import os
import shlex
from collections.abc import Mapping
from dataclasses import dataclass
from typing import override

from pydantic_ai.workspaces import CommandResult, WorkspaceCommand
from pydantic_ai_harness.smol_sandbox import SmolSandboxBackend

from services.sandbox.gitenv import COMMIT_EMAIL, COMMIT_NAME

GUEST_USER = "agent"

_SYSTEM_BUNDLE = "/etc/ssl/certs/ca-certificates.crt"
_GATE_CA = "/usr/local/share/ca-certificates/hephaestus-egress.crt"

#: `~` is the agent's home, so its paths mean the same in a command as in a file tool, and
#: packages install into the session folder, which outlives the machine.
GUEST_ENV = (
    ("HOME", "/home/agent"),
    (
        "PATH",
        "/home/agent/session/.local/bin:/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin",
    ),
    ("LANG", "C.UTF-8"),
    ("USER", "agent"),
    ("LOGNAME", "agent"),
    ("PYTHONUSERBASE", "/home/agent/session/.local"),
    ("PIP_USER", "1"),
    ("PIP_BREAK_SYSTEM_PACKAGES", "1"),
    ("GIT_AUTHOR_NAME", COMMIT_NAME),
    ("GIT_AUTHOR_EMAIL", COMMIT_EMAIL),
    ("GIT_COMMITTER_NAME", COMMIT_NAME),
    ("GIT_COMMITTER_EMAIL", COMMIT_EMAIL),
    # pip, requests, uv, Node and Deno read their own roots unless pointed at the system's.
    ("SSL_CERT_FILE", _SYSTEM_BUNDLE),
    ("PIP_CERT", _SYSTEM_BUNDLE),
    ("REQUESTS_CA_BUNDLE", _SYSTEM_BUNDLE),
    ("NODE_EXTRA_CA_CERTS", _SYSTEM_BUNDLE),
    ("DENO_CERT", _SYSTEM_BUNDLE),
)

#: Drops from the root that smol execs as to the agent account, keeping the environment.
#: `MachineConfig.user` sets only the init process's user, not later execs'.
AS_AGENT = ("setpriv", f"--reuid={GUEST_USER}", f"--regid={GUEST_USER}", "--init-groups", "--")


@dataclass(frozen=True, slots=True)
class GuestOwner:
    """The host uid and gid the guest account takes: the owner of the mounted folders."""

    uid: int
    gid: int

    @classmethod
    def of_this_process(cls) -> GuestOwner:
        """The platform's own user, which owns its data dir and the projects it mounts."""
        return cls(os.getuid(), os.getgid())


def account_setup(owner: GuestOwner, ca_pem: str | None = None) -> list[str]:
    """The root command that makes the agent account and trusts ``ca_pem``; `-o` allows a
    uid the image already gives another name, and the home is chowned alone because the
    folders under it are host mounts. The CA is appended to the bundle as well as placed
    for ``update-ca-certificates``, which a package install may rerun."""
    script = (
        f"groupadd -o -g {owner.gid} {GUEST_USER} && "
        f"useradd -o -u {owner.uid} -g {owner.gid} -d /home/{GUEST_USER} -M -s /bin/bash "
        f"{GUEST_USER} && chown {GUEST_USER}:{GUEST_USER} /home/{GUEST_USER}"
    )
    if ca_pem is not None:
        pem = shlex.quote(ca_pem.strip() + "\n")
        script += (
            f" && printf %s {pem} > {_GATE_CA} && chmod 0644 {_GATE_CA}"
            f" && cat {_GATE_CA} >> {_SYSTEM_BUNDLE}"
        )
    return ["sh", "-c", script]


class AgentBackend(SmolSandboxBackend):
    """A machine handle whose commands run as the agent account rather than root."""

    @override
    async def run(
        self,
        command: WorkspaceCommand,
        *,
        shell: bool = False,
        env: Mapping[str, str] | None = None,
        timeout: float | None = None,
    ) -> CommandResult:
        # A mismatched `shell` and command type is passed through for the library to refuse.
        if isinstance(command, str) and shell:
            command, shell = [*AS_AGENT, "/bin/sh", "-c", command], False
        elif not isinstance(command, str | bytes) and not shell:
            command = [*AS_AGENT, *command]
        return await super().run(command, shell=shell, env=env, timeout=timeout)
