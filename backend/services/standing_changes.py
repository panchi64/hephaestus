"""Which standing-instruction files hold what the agent left there unapproved
(``models/standing_change.py``), and what each run has seen of them."""

from __future__ import annotations

import asyncio
import hashlib
from collections.abc import AsyncGenerator, Callable, Iterable, Mapping
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine, delete
from sqlmodel import Session, col, select

from core.db import in_session, upsert
from models._fields import utcnow
from models.standing_change import StandingChange
from services.vm.guest_writes import GuestWrites

#: What a file looked like to ``os.stat``: inode, size and modification time, or None when
#: it was not there. A changed signature is a changed file, through any name or link.
type Signature = tuple[int, int, int, int] | None


#: Workspaces whose last look is remembered.
_WORKSPACES_KEPT = 512


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _inode(signature: Signature) -> int:
    return signature[0] if signature is not None else 0


@dataclass(frozen=True, slots=True)
class _Look:
    signatures: dict[Path, Signature]
    #: The machines' write log number taken just before this look's read.
    seq: int


class StandingChanges:
    """Records what the agent left in standing-instruction files without an approval, and
    forgets it once an approved write replaces it."""

    def __init__(self, engine: Engine, writes: GuestWrites) -> None:
        self._engine: Engine = engine
        self._writes: GuestWrites = writes
        # The digest of the last approved write to each file. In memory: it only has to
        # outlive the call that made the write, so the run's next look doesn't record it.
        self._approved: dict[Path, str] = {}
        # The last look at each workspace's files, oldest first; kept across turns, so a
        # process a turn left running is still caught by the next one.
        self._seen: dict[str, _Look] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        #: Host-side tool calls running in each workspace, and the workspaces where one
        #: ended since the last look.
        self._host_calls: dict[str, int] = {}
        self._host_called: set[str] = set()

    async def mark(self, host: Path, data: bytes) -> None:
        """``host`` now holds ``data``, which the agent left there unapproved."""
        row = {"host_path": str(host), "sha256": digest(data), "changed_at": utcnow()}
        statement = upsert(self._engine, StandingChange).values(**row)
        statement = statement.on_conflict_do_update(
            index_elements=["host_path"],
            set_={"sha256": row["sha256"], "changed_at": row["changed_at"]},
        )

        def work(session: Session) -> None:
            _ = session.exec(statement)

        await in_session(self._engine, work)

    async def approve(self, host: Path, data: bytes) -> None:
        """An approved write left ``data`` at ``host``."""
        self._approved[host] = digest(data)
        await self._clear([host])

    def approved(self, host: Path, data: bytes) -> bool:
        return self._approved.get(host) == digest(data)

    async def forget_files(self, hosts: Iterable[Path]) -> None:
        """Each of ``hosts`` is gone, so nothing it held is recorded any longer."""
        await self._clear(hosts)

    async def left_unapproved(self, hosts: Iterable[Path]) -> dict[Path, str]:
        """The digest the agent last left unapproved at each of ``hosts`` that has one."""
        paths = [str(host) for host in hosts]
        if not paths:
            return {}

        def work(session: Session) -> dict[Path, str]:
            rows = session.exec(
                select(StandingChange).where(col(StandingChange.host_path).in_(paths))
            ).all()
            return {Path(row.host_path): row.sha256 for row in rows}

        return await in_session(self._engine, work)

    @asynccontextmanager
    async def host_call(self, workspace: str) -> AsyncGenerator[None]:
        """One of the agent's tools that writes from the host, not its machine, runs in
        ``workspace``: whatever changes while it runs may be its."""
        self._host_calls[workspace] = self._host_calls.get(workspace, 0) + 1
        try:
            yield
        finally:
            self._host_calls[workspace] -= 1
            if not self._host_calls[workspace]:
                del self._host_calls[workspace]
            # Until a look starts after this, whatever that look finds changed may be its.
            self._host_called.add(workspace)

    async def look[T](
        self, workspace: str, read: Callable[[], tuple[T, Mapping[Path, Signature]]]
    ) -> tuple[T, list[Path]]:
        """Read ``workspace``'s standing files with ``read`` (in a worker thread) and
        return what it found beside the files that changed since the last look and that
        the agent wrote; what the operator changed becomes the baseline unrecorded.

        The agent wrote a change when its machine reports the write, or when one of its
        :meth:`host_call` tools ran at any time between the two looks. A change the
        machines' watch can't vouch for counts as the agent's.

        Looks at one workspace take turns, each from its read to its baseline, so no two
        compare against the same baseline or leave an older one behind."""
        async with self._locks.setdefault(workspace, asyncio.Lock()):
            writes = self._writes
            host_call = workspace in self._host_calls or workspace in self._host_called
            self._host_called.discard(workspace)
            # Taken before the read: a write landing during it falls in the next window too.
            start = writes.seq()
            found, now = await asyncio.to_thread(read)
            before = self._seen.pop(workspace, None)
            self._seen[workspace] = _Look(dict(now), start)
            self._forget_oldest()
            if before is None:
                return found, []
            mine = before.signatures
            changed = [path for path in {*mine, *now} if mine.get(path) != now.get(path)]
            if not changed or host_call:
                return found, changed
            # Settled after the read, so every machine write the read saw is in the log.
            settled = await writes.settle()
            return found, [
                path
                for path in changed
                if writes.wrote(
                    path,
                    before.seq,
                    settled,
                    inode=_inode(now.get(path)),
                    replaced=_inode(mine.get(path)) != _inode(now.get(path)),
                )
                is not False
            ]

    def _forget_oldest(self) -> None:
        """Past the limit, the oldest workspace's next look becomes a fresh baseline."""
        while len(self._seen) > _WORKSPACES_KEPT:
            oldest = next(iter(self._seen))
            del self._seen[oldest]
            self._host_called.discard(oldest)
            lock = self._locks.get(oldest)
            if lock is not None and not lock.locked():
                del self._locks[oldest]

    async def _clear(self, hosts: Iterable[Path]) -> None:
        paths = [str(host) for host in hosts]
        if not paths:
            return

        def work(session: Session) -> None:
            _ = session.exec(delete(StandingChange).where(col(StandingChange.host_path).in_(paths)))

        await in_session(self._engine, work)
