"""How a machine's binds reach the guest: as few folder shares as expose nothing more, each
bound into place by root at boot.

smol hands the guest kernel each share as one command-line environment variable, and the
kernel takes only so many. A bind therefore rides a share that already holds its folder and
has the same mode, so every read-only bind is exported read-only by the host itself. Shares
sit under a root-only staging folder, so the agent reaches a folder only through its bind.
"""

from __future__ import annotations

import os
import platform
import shlex
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

import smol

from .errors import MachineUnavailableError
from .spec import Bind, Cover

#: Not under `/run`: the guest's runtime copies what is there into a 64 MB tmpfs at boot, so a
#: larger folder would keep the machine from starting.
STAGING = "/srv/hm"
#: What a covered file says in the machine.
COVER_NOTE = "The shell doesn't reach this file; read it with files_read_file."

#: Shares a machine boots with, without and with a network, measured on each architecture. On
#: aarch64 (smolmachines 1.36.1) smol's own variables take the rest of the guest kernel's 32
#: init environment slots; on x86_64 (1.45.16) libkrun runs out of interrupt lines first.
_MAX_SHARES = {"x86_64": (8, 7)}
MAX_SHARES_OFFLINE, MAX_SHARES_ONLINE = _MAX_SHARES.get(platform.machine(), (18, 10))
#: libkrun's kernel command-line buffer on aarch64, its closing NUL included (measured).
CMDLINE_MAX = 2048
#: The command line without its shares and the machine's name, measured on 1.36.1 and
#: rounded up for a host DNS server written as an IPv6 address.
_LINE_BASE_OFFLINE = 640
_LINE_BASE_ONLINE = 930


@dataclass(frozen=True, slots=True)
class Share:
    """A host folder the machine boots with, at ``STAGING/<index>``."""

    source: str
    read_only: bool


@dataclass(frozen=True, slots=True)
class Placed:
    """A bind and where it sits in the guest's staging."""

    bind: Bind
    staged: str


@dataclass(frozen=True, slots=True)
class Layout:
    """The shares a machine boots with, the binds made from them, and the folders covered."""

    shares: tuple[Share, ...]
    placed: tuple[Placed, ...]
    covers: tuple[Cover, ...] = ()

    def mounts(self) -> list[smol.MountSpec]:
        """Each share, live: a staged mount would be a guest-local copy, so the operator's
        editor would not see a write until the machine synced it back."""
        return [
            smol.MountSpec(
                source=s.source, target=f"{STAGING}/{i}", read_only=s.read_only, staged=False
            )
            for i, s in enumerate(self.shares)
        ]

    def check(self, *, online: bool, name: str) -> None:
        """Raise when the machine called ``name`` could not boot with these shares."""
        cap = MAX_SHARES_ONLINE if online else MAX_SHARES_OFFLINE
        network = "with network access" if online else "without network access"
        if len(self.shares) > cap:
            raise MachineUnavailableError(
                f"too many folders to mount: this conversation needs {len(self.shares)} "
                + f"separate folder shares, and a VM {network} holds at most {cap}. Each "
                + "project it may write takes two, one of them for its git folder; "
                + "releasing the write lease on a project it no longer needs, or the operator "
                + "removing a folder they added, frees them"
            )
        if self.line_length(online=online, name=name) >= CMDLINE_MAX:
            raise MachineUnavailableError(
                f"too many folders to mount: the {len(self.shares)} folder shares this "
                + f"conversation needs don't fit the VM's boot settings {network}"
            )

    def line_length(self, *, online: bool, name: str) -> int:
        """The guest kernel's command line, in bytes, as smol writes it for these shares."""
        base = _LINE_BASE_ONLINE if online else _LINE_BASE_OFFLINE
        words = (
            f'"SMOLVM_MOUNT_{i}=smolvm{i}:{m.target}:{"ro" if m.read_only else "rw"}" '
            for i, m in enumerate(self.mounts())
        )
        return base + len(name) + sum(len(w) for w in words)

    def script(self) -> list[str]:
        """The root command that closes the staging to the agent, binds every folder into
        place and covers the covered ones; it refuses a path that a link has redirected
        since the layout was planned."""
        lines = [
            "set -eu",
            f"chmod 700 {STAGING}",
            'bind() { mkdir -p -- "$2"; '
            + 'if [ "$(realpath -e -- "$1")" != "$1" ] || [ "$(realpath -e -- "$2")" != "$2" ]; '
            + 'then echo "$2 is reached through a link" >&2; exit 1; fi; '
            + 'mount --bind "$1" "$2"; '
            + 'if [ "$3" = ro ]; then mount -o remount,bind,ro "$2"; fi; }',
        ]
        for p in sorted(self.placed, key=lambda p: len(PurePosixPath(p.bind.target).parts)):
            mode = "ro" if p.bind.read_only else "rw"
            lines.append(f"bind {shlex.quote(p.staged)} {shlex.quote(_norm(p.bind.target))} {mode}")
        for cover in self.covers:
            # Holds against an agent without root; guest root could unmount it.
            target = shlex.quote(_norm(cover.target))
            lines.append(
                f'mkdir -p -- {target}; [ "$(realpath -e -- {target})" = {target} ] || '
                + f"{{ echo {target} is reached through a link >&2; exit 1; }}; "
                + f"mount -t tmpfs -o size=64k,mode=0755,nosuid,nodev,noexec tmpfs {target}"
            )
            for name in cover.names:
                note = shlex.quote(f"{_norm(cover.target)}/{name}")
                lines.append(
                    f"printf '%s\\n' {shlex.quote(COVER_NOTE)} > {note}; chmod 0444 {note}"
                )
            lines.append(f"mount -o remount,bind,ro {target}")
        return ["sh", "-c", "\n".join(lines)]


#: Paths one lock command takes, so its script stays under the kernel's limit on an argument.
_LOCKS_PER_COMMAND = 100


def lock_commands(paths: Sequence[str]) -> list[list[str]]:
    """The root commands that make each guest path read-only where it is, without a share of
    its own. A lock follows its folder through a rename, and holds against an agent without
    root."""
    commands: list[list[str]] = []
    for start in range(0, len(paths), _LOCKS_PER_COMMAND):
        lines = [
            "set -eu",
            'lock() { [ "$(realpath -e -- "$1")" = "$1" ] || '
            + '{ echo "$1 is reached through a link" >&2; exit 1; }; '
            + 'mount --bind "$1" "$1"; mount -o remount,bind,ro "$1"; }',
            *(f"lock {shlex.quote(p)}" for p in paths[start : start + _LOCKS_PER_COMMAND]),
        ]
        commands.append(["sh", "-c", "\n".join(lines)])
    return commands


def plan(binds: Sequence[Bind], covers: Sequence[Cover] = ()) -> Layout:
    """The shares ``binds`` need and where each bind sits in them, and the ``covers``. Reads
    the host folders: a bind rides a share only through real folders, never a link."""
    shares: list[Share] = [Share(str(parent), True) for parent in _whole_parents(binds)]
    placed: list[Placed] = []
    # Outer folders first, so a nested bind finds the share that holds it.
    for b in sorted(binds, key=lambda b: len(PurePosixPath(b.source).parts)):
        found = _ride(shares, b)
        if found is None:
            shares.append(Share(_norm(b.source), b.read_only))
            found = (len(shares) - 1, "")
        index, rel = found
        placed.append(Placed(b, f"{STAGING}/{index}" + (f"/{rel}" if rel else "")))
    return Layout(tuple(shares), tuple(placed), tuple(covers))


def _norm(path: str) -> str:
    return str(PurePosixPath(path))


def _ride(shares: Sequence[Share], b: Bind) -> tuple[int, str] | None:
    """The share ``b`` can sit in, and its path inside it."""
    source = PurePosixPath(b.source)
    for index, share in enumerate(shares):
        root = PurePosixPath(share.source)
        if share.read_only != b.read_only:
            continue
        if source == root:
            return index, ""
        if root in source.parents and _real_below(root, source):
            return index, str(source.relative_to(root))
    return None


def _real_below(root: PurePosixPath, source: PurePosixPath) -> bool:
    """Whether ``source`` is the folder it names under ``root``, with no link on the way."""
    try:
        real_root = Path(root).resolve(strict=True)
        return Path(source).resolve(strict=True) == real_root / source.relative_to(root)
    except OSError:
        return False


def _whole_parents(binds: Sequence[Bind]) -> list[PurePosixPath]:
    """Folders holding nothing but two or more read-only binds' folders, which share one
    read-only share instead of taking one each."""
    groups: dict[PurePosixPath, set[str]] = {}
    for b in binds:
        if b.read_only:
            source = PurePosixPath(b.source)
            groups.setdefault(source.parent, set()).add(source.name)
    whole: list[PurePosixPath] = []
    for parent, names in groups.items():
        if len(names) < 2 or parent == parent.parent:
            continue
        try:
            entries = os.listdir(parent)
        except OSError:
            continue
        if set(entries) <= names and all(
            (Path(parent) / name).is_dir() and not (Path(parent) / name).is_symlink()
            for name in entries
        ):
            whole.append(parent)
    return whole
