"""Which shared files the agents wrote: their machines' processes, and their tools that
write from the host.

Every conversation machine runs ``vm/write_watch.py`` as root from the moment it boots until
it is deleted. The watch reports a content write or a rename only when a process inside the
machine makes it. An agent's tool that writes from the host (the file tools) runs inside
:meth:`GuestWrites.host_call`, which marks the folders it may write for as long as it runs.
A file changed in place on the host that no report names, outside any such call, was
changed by the operator (or another host program), not by anything an agent did. That is
what lets the platform tell the operator's edits from the agents', live, while they work.

What the watch cannot see from either side is a name made to point elsewhere without a
write: a link, a symlink, a new folder, a delete. A path that now names another file, or
none, is therefore unknown whenever a machine that mounts it was running.

One log covers every agent, because agents share host folders: a sub-agent writes the
project its parent reads. Each report gets the log's next number, by host path and inode.
A reader takes :meth:`GuestWrites.seq` before reading the files and
:meth:`GuestWrites.settle` after, and asks :meth:`GuestWrites.wrote` about the window
between an earlier read's first number and this one's second. A window one of the machines
mounting that path may have missed, or a host call on it overlaps, answers None: the
writer is unknown.
"""

from __future__ import annotations

import asyncio
import json
import logging
from collections.abc import AsyncGenerator, AsyncIterator, Iterable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol, cast

import smol

from core.bounded import BoundedDict
from core.tasks import STOP_TIMEOUT_S, cancel_and_wait

from .guest import GUEST_USER
from .spec import Bind

logger = logging.getLogger(__name__)

#: Where ``build_image.sh`` installs the watch.
WATCH_SCRIPT = "/opt/hephaestus/write_watch.py"
_BARRIER_DIR = "/run/hephaestus/watch"
#: How long a machine's watch has to report ready, and a barrier to come back.
_READY_S = 15.0
_BARRIER_S = 2.0
#: Reports kept by path and by inode, and finished host calls; a window older than the
#: oldest dropped is unknown.
_KEPT = 200_000
_HOST_CALLS_KEPT = 10_000
#: Kills every process of the agent's until none is left but the dead; a fork loop can
#: outlive one pass. Fails when they keep coming.
_KILL_ALL = (
    "for _ in $(seq 50); do "
    + f"ps -u {GUEST_USER} -o stat= | grep -qv '^Z' || exit 0; "
    + f"pkill -KILL -u {GUEST_USER}; "
    + "done; exit 1"
)

#: A window ``(after, until)``, ``until`` None while it lasts.
type Span = tuple[int, int | None]


class WatchEnded(Exception):
    """A machine's watch stopped before answering a barrier."""


class Guest(Protocol):
    """What of a machine the watch uses."""

    async def exec(
        self, command: list[str], opts: smol.ExecOptions | None = None
    ) -> smol.ExecResult: ...

    def exec_stream(
        self, command: list[str], opts: smol.ExecOptions | None = None
    ) -> AsyncIterator[dict[str, object]]: ...


@dataclass
class _Watch:
    """One machine key's watch, across the machines it has had."""

    #: Every host folder a machine of this key has mounted writable.
    roots: set[Path] = field(default_factory=set[Path])
    #: When a machine of this key was running, so could re-point a name unreported.
    alive: list[Span] = field(default_factory=list[Span])
    #: When a machine of this key may have written unreported.
    gaps: list[Span] = field(default_factory=list[Span])
    machine: Guest | None = None
    #: The current machine's writable guest folders and the host folders they are.
    hosts: list[tuple[str, Path]] = field(default_factory=list[tuple[str, Path]])
    stream: asyncio.Task[None] | None = None
    ready: asyncio.Event = field(default_factory=asyncio.Event)
    barriers: dict[int, asyncio.Future[None]] = field(
        default_factory=dict[int, asyncio.Future[None]]
    )
    #: The current machine's watch lost track; its gap lasts until the machine is gone.
    lost: bool = False
    #: A machine of this key outlived its delete; its gap and life never end.
    escaped: bool = False


@dataclass
class _HostCall:
    """A tool writing from the host under ``roots``, from ``after`` until ``until``."""

    roots: tuple[Path, ...]
    after: int
    until: int | None = None


def _added(key: str) -> str:
    """The key of the watch over a machine's added folders, which no machine's own key is."""
    return f"{key}\0added"


def _covers(roots: Iterable[Path], host: Path) -> bool:
    return any(root == host or root in host.parents for root in roots)


def _writable_binds(binds: Iterable[Bind]) -> list[tuple[str, Path]]:
    """Each writable bind's guest folder and host folder, longest guest folder first so a
    nested bind wins over the one it sits in."""
    pairs = [(b.target.rstrip("/"), Path(b.source)) for b in binds if not b.read_only]
    return sorted(pairs, key=lambda pair: len(pair[0]), reverse=True)


def host_path(hosts: list[tuple[str, Path]], guest: str) -> Path | None:
    """The host path ``guest`` names through the machine's writable binds, if any."""
    for prefix, root in hosts:
        if guest == prefix:
            return root
        if guest.startswith(prefix + "/"):
            return root / guest[len(prefix) + 1 :]
    return None


def _overlaps(spans: list[Span], since: int, until: int) -> bool:
    return any(after < until and (end is None or end > since) for after, end in spans)


def _open(spans: list[Span], at: int) -> None:
    if not any(end is None for _, end in spans):
        spans.append((at, None))


def _close(spans: list[Span], at: int) -> list[Span]:
    return [(after, at if end is None else end) for after, end in spans]


class GuestWrites:
    """The write log of every conversation machine."""

    def __init__(self) -> None:
        self._seq: int = 0
        #: Each host path a guest process wrote (or renamed to), and the number it got.
        self._written: BoundedDict[Path, int] = BoundedDict(
            _KEPT, on_evict=lambda _, number: self._forget(number)
        )
        #: The same by inode, which guest and host share: a write through a hard link
        #: names the link, not the file.
        self._written_inodes: BoundedDict[int, int] = BoundedDict(
            _KEPT, on_evict=lambda _, number: self._forget(number)
        )
        #: The newest number dropped from the log; windows before it are unknown.
        self._forgotten: int = 0
        self._watches: dict[str, _Watch] = {}
        self._next_barrier: int = 0
        #: Host calls running or finished, oldest first.
        self._host_calls: list[_HostCall] = []
        self._host_calls_done: int = 0

    async def watch(self, key: str, machine: Guest, binds: Iterable[Bind]) -> None:
        """Start the watch in ``key``'s new machine and return once it reports ready. A
        watch that doesn't start leaves the machine's writes unknown; it never fails the
        machine.

        The folders the operator added have a watch of their own: they can be too large to
        follow, which must not lose track of the thread's projects."""
        held = list(binds)
        added = [b for b in held if b.added and not b.read_only]
        await self._start(key, machine, [b for b in held if not b.added])
        if added:
            await self._start(_added(key), machine, added)

    async def _start(self, key: str, machine: Guest, binds: Iterable[Bind]) -> None:
        watch = self._watches.setdefault(key, _Watch())
        watch.machine = machine
        watch.hosts = _writable_binds(binds)
        watch.roots.update(root for _, root in watch.hosts)
        watch.ready = asyncio.Event()
        watch.lost = False
        self._seq += 1
        _open(watch.alive, self._seq)
        roots = [prefix for prefix, _ in watch.hosts]
        stream = watch.stream = asyncio.create_task(self._follow(key, watch, machine, roots))
        ready = asyncio.create_task(watch.ready.wait())
        try:
            _ = await asyncio.wait(
                (ready, stream), timeout=_READY_S, return_when=asyncio.FIRST_COMPLETED
            )
        finally:
            _ = ready.cancel()
        if not watch.ready.is_set():
            # Called before the machine is handed out, so nothing of the agent's has run
            # yet: its writes are unknown from here.
            logger.warning("vm: the write watch did not start for %s", key)
            self._open_gap(watch)

    async def ending(self, key: str) -> None:
        """``key``'s machine is about to be deleted: stop every process of the agent's, so
        nothing writes after the last report, take that report, and stop following it."""
        for each in (key, _added(key)):
            await self._end(each)

    async def _end(self, key: str) -> None:
        watch = self._watches.get(key)
        if watch is None or watch.machine is None:
            return
        machine, stream = watch.machine, watch.stream
        settled = False
        if stream is not None and not stream.done():
            try:
                result = await machine.exec(["sh", "-c", _KILL_ALL], smol.ExecOptions(user="0"))
            except smol.SmolError:
                result = None
            if result is not None and result.exit_code == 0:
                settled = await self._barrier(watch, machine)
        # Unhooked before the stream stops, so its end doesn't read as a lost watch.
        watch.machine = None
        if stream is not None:
            await cancel_and_wait(stream, STOP_TIMEOUT_S)
        watch.stream = None
        if not settled:
            self._open_gap(watch)

    def ended(self, key: str, *, deleted: bool) -> None:
        """``key``'s machine was deleted, so nothing of it writes any more; or it was not
        confirmed deleted, so it may write unreported for good."""
        self._ended(key, deleted=deleted)
        if _added(key) in self._watches:
            self._ended(_added(key), deleted=deleted)

    def _ended(self, key: str, *, deleted: bool) -> None:
        watch = self._watches.setdefault(key, _Watch())
        if not deleted:
            watch.escaped = True
            self._open_gap(watch)
            return
        watch.lost = False
        self._close_gap(watch)
        if not watch.escaped:
            self._seq += 1
            watch.alive = _close(watch.alive, self._seq)
        if not watch.roots and not watch.escaped:
            del self._watches[key]

    def seq(self) -> int:
        """The newest number the log has given, without waiting."""
        return self._seq

    @asynccontextmanager
    async def host_call(self, roots: Iterable[Path]) -> AsyncGenerator[None]:
        """An agent's tool that writes from the host runs, and may change anything under
        ``roots`` until it returns."""
        self._seq += 1
        call = _HostCall(tuple(roots), self._seq)
        self._host_calls.append(call)
        try:
            yield
        finally:
            self._seq += 1
            call.until = self._seq
            self._host_calls_done += 1
            self._drop_host_calls()

    async def settle(self, paths: Iterable[Path] | None = None) -> int:
        """A number at or after every write to ``paths`` (None: anywhere) the running
        machines made before this call. A machine whose barrier fails is marked unknown
        from before the call on.

        Only the machines that mount one of ``paths`` are asked, so one wedged machine
        holds up only the readers of its own folders."""
        wanted = None if paths is None else list(paths)
        running = [
            (w, w.machine)
            for w in self._watches.values()
            if w.machine is not None
            and (wanted is None or any(_covers(w.roots, path) for path in wanted))
        ]
        start = self._seq
        results = await asyncio.gather(*(self._barrier(w, m) for w, m in running))
        for (watch, machine), ok in zip(running, results, strict=True):
            # A machine that ended meanwhile was settled by its own last barrier.
            if not ok and watch.machine is machine:
                self._open_gap(watch, after=start)
        # A tick of its own, so a window between two settles is never empty: a gap is a
        # stretch of time, and a write the watch missed got no number of its own.
        self._seq += 1
        return self._seq

    def wrote(
        self, host: Path, since: int, until: int, *, inode: int, replaced: bool
    ) -> bool | None:
        """Whether a process in a machine wrote ``host`` (or renamed it, or a folder it is
        in) after ``since`` and by ``until``; None when that can't be told.

        Args:
            host: The file on the host.
            since: The window's start, taken before the earlier read of ``host``.
            until: The window's end, settled after the later read.
            inode: ``host``'s inode as the later read found it; 0 when it was gone.
            replaced: The name points at another file than at the earlier read, or at one
                where there was none, or at none: a link, a symlink or a delete may have
                done it, which no report names.

        Returns:
            True for a reported write; None when an agent may have changed it unreported
            (a gap in a mounting machine's watch, ``replaced`` while one ran, or a host
            call on it); False when no agent did.
        """
        for path in (host, *host.parents):
            number = self._written.get(path)
            if number is not None and since < number <= until:
                return True
        number = self._written_inodes.get(inode) if inode else None
        if number is not None and since < number <= until:
            return True
        if since < self._forgotten:
            return None
        for call in self._host_calls:
            if _covers(call.roots, host) and _overlaps([(call.after, call.until)], since, until):
                return None
        for watch in self._watches.values():
            if not _covers(watch.roots, host):
                continue
            if _overlaps(watch.gaps, since, until):
                return None
            if replaced and _overlaps(watch.alive, since, until):
                return None
        return False

    def _open_gap(self, watch: _Watch, *, after: int | None = None) -> None:
        """From ``after`` (now, by default) ``watch``'s machine may write unreported. Both
        ends of a gap tick the clock, so a gap spans at least one number however soon it
        closes."""
        _open(watch.gaps, self._seq if after is None else after)
        self._seq += 1

    def _close_gap(self, watch: _Watch) -> None:
        """What ``watch``'s machine writes is reported again from now, unless its watch
        lost track or it escaped."""
        if watch.lost or watch.escaped or not any(end is None for _, end in watch.gaps):
            return
        self._seq += 1
        watch.gaps = _close(watch.gaps, self._seq)

    async def _barrier(self, watch: _Watch, machine: Guest) -> bool:
        if watch.stream is None or watch.stream.done():
            return False
        self._next_barrier += 1
        number = self._next_barrier
        done = asyncio.get_running_loop().create_future()
        watch.barriers[number] = done
        try:
            result = await machine.exec(
                ["sh", "-c", f": > {_BARRIER_DIR}/b-{number}"], smol.ExecOptions(user="0")
            )
            if result.exit_code != 0:
                return False
            await asyncio.wait_for(done, _BARRIER_S)
        except TimeoutError, WatchEnded, smol.SmolError:
            return False
        finally:
            _ = watch.barriers.pop(number, None)
        self._close_gap(watch)
        return True

    async def _follow(self, key: str, watch: _Watch, machine: Guest, roots: list[str]) -> None:
        command = ["python3", WATCH_SCRIPT, *roots]
        # The stream yields output as it comes, not by line: a line may span two pieces.
        pending = ""
        try:
            async for event in machine.exec_stream(command, smol.ExecOptions(user="0")):
                if event.get("kind") != "stdout":
                    continue
                *lines, pending = (pending + str(event.get("data") or "")).split("\n")
                for line in lines:
                    self._take(key, watch, line)
        except smol.SmolError:
            logger.warning("vm: the write watch failed for %s", key, exc_info=True)
        finally:
            # From here until the machine goes its writes are unknown, unless it went.
            if watch.machine is machine:
                self._open_gap(watch)
            for waiting in watch.barriers.values():
                if not waiting.done():
                    waiting.set_exception(WatchEnded(key))

    def _take(self, key: str, watch: _Watch, line: str) -> None:
        if not line.strip():
            return
        try:
            report = cast(object, json.loads(line))
        except ValueError:
            report = None
        if not isinstance(report, dict):
            self._lose(key, watch, f"an unreadable report: {line[:200]!r}")
            return
        fields = cast(dict[str, object], report)
        if fields.get("ready") is True:
            watch.ready.set()
        elif isinstance(fields.get("w"), str):
            self._note(watch, fields)
        elif isinstance(number := fields.get("barrier"), int):
            held = fields.get("open")
            for entry in cast(list[object], held) if isinstance(held, list) else []:
                if isinstance(entry, dict):
                    # A file still open for writing may change any time: written now.
                    self._note(watch, cast(dict[str, object], entry))
            waiting = watch.barriers.get(number)
            if waiting is not None and not waiting.done():
                waiting.set_result(None)
        elif isinstance(reason := fields.get("lost"), str):
            self._lose(key, watch, reason)

    def _lose(self, key: str, watch: _Watch, reason: str) -> None:
        logger.warning("vm: the write watch for %s lost track: %s", key, reason)
        watch.lost = True
        self._open_gap(watch)

    def _note(self, watch: _Watch, report: dict[str, object]) -> None:
        """Log one ``{"w": guest path, "ino": inode}`` report."""
        guest = report.get("w")
        host = host_path(watch.hosts, guest) if isinstance(guest, str) else None
        inode = report.get("ino")
        known = isinstance(inode, int) and inode > 0
        # A write through a mount the agent made elsewhere names no bind; its inode is
        # still the file's.
        if host is None and not known:
            return
        self._seq += 1
        if host is not None:
            self._written[host] = self._seq
        if isinstance(inode, int) and known:
            self._written_inodes[inode] = self._seq

    def _drop_host_calls(self) -> None:
        """Past the limit, the oldest finished host calls go, and their windows with them."""
        while self._host_calls_done > _HOST_CALLS_KEPT:
            # Every finished call kept ended after the newest number forgotten.
            self._forget(min(c.until for c in self._host_calls if c.until is not None))

    def _forget(self, number: int) -> None:
        if number <= self._forgotten:
            return
        self._forgotten = number
        self._host_calls = [c for c in self._host_calls if c.until is None or c.until > number]
        self._host_calls_done = sum(c.until is not None for c in self._host_calls)
        for watch in self._watches.values():
            watch.gaps = [s for s in watch.gaps if s[1] is None or s[1] > number]
            watch.alive = [s for s in watch.alive if s[1] is None or s[1] > number]
        # A key with no machine and no span left can't change any answer.
        self._watches = {
            key: w
            for key, w in self._watches.items()
            if w.machine is not None or w.escaped or w.gaps or w.alive
        }
