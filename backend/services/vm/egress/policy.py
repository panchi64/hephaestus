"""What a conversation's machine may send out, and what it was stopped from sending."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable
from dataclasses import dataclass, field

from services.egress import domain_covers

#: Conversations whose grants are held; the least recently used one is dropped past this.
_MAX_CONVERSATIONS = 512


@dataclass(frozen=True, slots=True)
class EgressRules:
    """One machine's rules, refreshed each time a run uses it."""

    #: The key grants are kept under, which a spawned agent shares with its spawner.
    scratch_key: str
    #: The hosts it may reach, as smol's allowlist names them.
    allow_hosts: tuple[str, ...]
    #: Uploads and other ports pass unasked: the thread is at Full.
    uploads_free: bool = False


@dataclass(frozen=True, slots=True)
class Stopped:
    """A request or connection the machine was stopped from making."""

    #: What was attempted: `POST https://host/path`, or an address and port.
    attempt: str
    reason: str
    #: The host an upload grant would cover, or None when no grant can.
    host: str | None

    def describe(self) -> str:
        """What the agent is told after its command."""
        if self.host is None:
            return f"Stopped {self.attempt}: {self.reason}."
        return (
            f"Stopped {self.attempt}: {self.reason}, and sending data out of your computer "
            "needs the operator. If the task needs it, call `shell_request_egress` with "
            f'domains=["{self.host}"] and uploads=true, then run the command again.'
        )


@dataclass
class _Grants:
    hosts: set[str] = field(default_factory=set[str])


class UploadGrants:
    """The hosts each conversation may upload to, granted by the operator; in memory, so a
    restart asks again."""

    def __init__(self, max_conversations: int = _MAX_CONVERSATIONS) -> None:
        self._grants: OrderedDict[str, _Grants] = OrderedDict()
        self._max: int = max_conversations

    def grant(self, scratch_key: str, hosts: Iterable[str]) -> None:
        grants = self._grants.get(scratch_key)
        if grants is None:
            grants = self._grants[scratch_key] = _Grants()
            while len(self._grants) > self._max:
                _ = self._grants.popitem(last=False)
        self._grants.move_to_end(scratch_key)
        grants.hosts.update(hosts)

    def covers(self, scratch_key: str, host: str) -> bool:
        grants = self._grants.get(scratch_key)
        return grants is not None and domain_covers(host, grants.hosts)

    def forget(self, scratch_key: str) -> None:
        _ = self._grants.pop(scratch_key, None)
