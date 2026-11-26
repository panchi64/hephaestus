"""Which standing-instruction files hold what the agent left there unapproved
(``models/standing_change.py``), and what each run has seen of them."""

from __future__ import annotations

import asyncio
import hashlib
import logging
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine, delete
from sqlalchemy.exc import SQLAlchemyError
from sqlmodel import Session, col, select

from core.db import in_session, upsert
from models._fields import utcnow
from models.standing_change import StandingChange
from services.vm.guest_writes import GuestWrites

#: What a file looked like to ``os.stat``: inode, size and modification time, or None when
#: it was not there. A changed signature is a changed file, through any name or link.
type Signature = tuple[int, int, int, int] | None


logger = logging.getLogger(__name__)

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
        # Versions whose row could not be stored, still set aside for this process's life.
        self._unstored: dict[Path, set[str]] = {}
        # The last look at each workspace's files, oldest first; kept across turns, so a
        # process a turn left running is still caught by the next one.
        self._seen: dict[str, _Look] = {}
        self._locks: dict[str, asyncio.Lock] = {}

    async def mark(self, host: Path, data: bytes) -> None:
        """``host`` now holds ``data``, which the agent left there unapproved.

        A row the database refuses is logged and kept in memory instead: the write that
        left the file has landed, and its readers still set the version aside."""
        found = digest(data)
        row = {"host_path": str(host), "sha256": found, "changed_at": utcnow()}
        statement = upsert(self._engine, StandingChange).values(**row)
        statement = statement.on_conflict_do_update(
            index_elements=["host_path", "sha256"], set_={"changed_at": row["changed_at"]}
        )

        def work(session: Session) -> None:
            _ = session.exec(statement)

        try:
            await in_session(self._engine, work)
        except SQLAlchemyError:
            logger.exception(
                "Could not record an unapproved version of %s (sha256 %s); "
                + "it stays set aside only until restart",
                host,
                found,
            )
            self._unstored.setdefault(host, set()).add(found)

    async def approve(self, host: Path, data: bytes) -> None:
        """An approved write left ``data`` at ``host``. Every other version the agent left
        there stays its own: a put-back can bring one back."""
        found = self._approved[host] = digest(data)
        unstored = self._unstored.get(host)
        if unstored is not None:
            unstored.discard(found)

        def work(session: Session) -> None:
            _ = session.exec(
                delete(StandingChange).where(
                    col(StandingChange.host_path) == str(host),
                    col(StandingChange.sha256) == found,
                )
            )

        await in_session(self._engine, work)

    def approved(self, host: Path, data: bytes) -> bool:
        return self._approved.get(host) == digest(data)

    async def left_unapproved(self, hosts: Iterable[Path]) -> dict[Path, frozenset[str]]:
        """Every digest the agent left unapproved at each of ``hosts`` that has one."""
        wanted = list(hosts)
        paths = [str(host) for host in wanted]
        if not paths:
            return {}

        def work(session: Session) -> dict[Path, set[str]]:
            rows = session.exec(
                select(StandingChange).where(col(StandingChange.host_path).in_(paths))
            ).all()
            found: dict[Path, set[str]] = {}
            for row in rows:
                found.setdefault(Path(row.host_path), set()).add(row.sha256)
            return found

        found = await in_session(self._engine, work)
        for host in wanted:
            unstored = self._unstored.get(host)
            if unstored:
                found.setdefault(host, set()).update(unstored)
        return {host: frozenset(digests) for host, digests in found.items()}

    async def look[T](
        self, workspace: str, read: Callable[[], tuple[T, Mapping[Path, Signature]]]
    ) -> tuple[T, list[Path]]:
        """Read ``workspace``'s standing files with ``read`` (in a worker thread) and
        return what it found beside the files that changed since the last look and that
        an agent may have written; what the operator changed becomes the baseline
        unrecorded. A change the write log (``GuestWrites``) can't vouch for counts as an
        agent's.

        Looks at one workspace take turns, each from its read to its baseline, so no two
        compare against the same baseline or leave an older one behind."""
        async with self._locks.setdefault(workspace, asyncio.Lock()):
            writes = self._writes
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
            if not changed:
                return found, changed
            # Settled after the read, so every machine write the read saw is in the log.
            settled = await writes.settle(changed)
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
            lock = self._locks.get(oldest)
            if lock is not None and not lock.locked():
                del self._locks[oldest]
