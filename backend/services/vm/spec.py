"""What a conversation machine is booted with: its binds and the hosts it may reach."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class Bind:
    """A host folder at ``target`` in the machine."""

    source: str
    target: str
    read_only: bool
    #: A folder the operator added to the thread, which may hold repositories of their own.
    added: bool = False


@dataclass(frozen=True, slots=True)
class Cover:
    """A folder in the machine hidden behind an empty read-only one, which holds, under
    each of ``names``, a note that the file tools read the folder."""

    target: str
    names: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class MachineSpec:
    """What a machine mounts and reaches; a change of anything but the hosts restarts it."""

    binds: tuple[Bind, ...]
    #: The hosts it may reach, or None for no network.
    allow_hosts: tuple[str, ...] | None
    covers: tuple[Cover, ...] = ()

    def same_but_hosts(self, other: MachineSpec) -> bool:
        """Whether only the allowlist differs, which a running machine can take live."""
        return (
            self.binds == other.binds
            and self.covers == other.covers
            and self.allow_hosts is not None
            and other.allow_hosts is not None
        )
