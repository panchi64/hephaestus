"""How a command the VM's fence stopped is reported.

A conversation's VM resolves only the hosts its egress allowlist names, so a refused host
shows up as a name-resolution failure. The result is a note for the model and, where the
output names the host, the host itself, which the command card offers to allow.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from .network_errors import mentions_no_network


@dataclass(frozen=True, slots=True)
class Refusal:
    """A fence's refusal: what the model should do about it, and the denied host when the
    output names one."""

    note: str
    denied_host: str | None = None


#: The places a client names the host it was reaching: curl's and Python's resolvers, a
#: URL, urllib3's pool.
_HOST_CANDIDATES = (
    re.compile(r"Could not resolve host: ([A-Za-z0-9][A-Za-z0-9.-]*)"),
    re.compile(r"""host=['"]([^'"\s]+)['"]"""),
    re.compile(r"https?://([A-Za-z0-9][A-Za-z0-9.-]*[A-Za-z0-9])"),
)

_READ_ONLY_NOTE = (
    "A project you may only read is mounted read-only. To change it, edit the file "
    "with the `files_*` tools, which ask the operator once and then let this thread "
    "write that project, and run the command again."
)


def is_egress_denied(text: str) -> bool:
    """Whether ``text`` reads as a connection that never left the VM."""
    return mentions_no_network(text)


def denied_host(text: str) -> str | None:
    """The host a refused connection was for, when ``text`` names it."""
    if not mentions_no_network(text):
        return None
    for pattern in _HOST_CANDIDATES:
        match = pattern.search(text)
        if match is not None:
            return match.group(1).rstrip(".").lower()
    return None


def egress_note(host: str | None) -> str:
    named = f" (`{host}`)" if host else ""
    return (
        f"Your VM could not reach a host{named}: it reaches only the hosts this conversation "
        "is allowed, and none while the platform is offline. Ask for it with "
        "`code_request_egress`, then run the command again."
    )


def vm_refusal(*, ok: bool, stdout: str, stderr: str) -> Refusal | None:
    """What the model should do about a refusal by the VM's fence, or None."""
    text = f"{stdout}\n{stderr}"
    if not ok and mentions_no_network(text):
        host = denied_host(text)
        return Refusal(egress_note(host), host)
    if "Read-only file system" in text:
        return Refusal(_READ_ONLY_NOTE)
    return None
