"""What a conversation machine is booted with: its binds and the hosts it may reach."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Bind:
    """A host folder at ``target`` in the machine."""

    source: str
    target: str
    read_only: bool


@dataclass(frozen=True, slots=True)
class MachineSpec:
    """What a machine mounts and reaches; a change of anything but the hosts restarts it."""

    binds: tuple[Bind, ...]
    #: The hosts it may reach, or None for no network.
    allow_hosts: tuple[str, ...] | None

    def same_but_hosts(self, other: MachineSpec) -> bool:
        """Whether only the allowlist differs, which a running machine can take live."""
        return (
            self.binds == other.binds
            and self.allow_hosts is not None
            and other.allow_hosts is not None
        )
