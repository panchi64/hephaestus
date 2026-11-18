"""Which standing-instruction files hold what the agent left there unapproved
(``models/standing_change.py``), and what each run has seen of them."""

from __future__ import annotations

import hashlib
from collections.abc import Awaitable, Callable, Iterable, Mapping
from pathlib import Path

from sqlalchemy import Engine, delete
from sqlmodel import Session, col, select

from core.db import in_session, upsert
from models._fields import utcnow
from models.standing_change import StandingChange

#: What a file looked like to ``os.stat``: inode, size and modification time, or None when
#: it was not there. A changed signature is a changed file, through any name or link.
type Signature = tuple[int, int, int] | None


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


class StandingChanges:
    """Records what the agent left in standing-instruction files without an approval, and
    forgets it once an approved write replaces it."""

    def __init__(self, engine: Engine) -> None:
        self._engine: Engine = engine
        # The digest of the last approved write to each file. In memory: it only has to
        # outlive the call that made the write, so the run's next look doesn't record it.
        self._approved: dict[Path, str] = {}
        # Each live run's last look at the files, by run id.
        self._seen: dict[str, dict[Path, Signature]] = {}
        # Each live run's last look, to take once more when its turn ends.
        self._last_looks: dict[str, Callable[[], Awaitable[object]]] = {}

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

    def look(self, run_id: str, now: Mapping[Path, Signature]) -> list[Path] | None:
        """The files whose signature changed since ``run_id`` last looked, or None on its
        first look, which is the baseline: what was there when the run began is not its."""
        before = self._seen.get(run_id)
        self._seen[run_id] = dict(now)
        if before is None:
            return None
        return [path for path in {*before, *now} if before.get(path) != now.get(path)]

    def keep_last_look(self, run_id: str, look: Callable[[], Awaitable[object]]) -> None:
        """What :meth:`end` runs for ``run_id``: a look with the run's own view of its home."""
        self._last_looks[run_id] = look

    async def end(self, run_id: str) -> None:
        """The turn ended: look once more, for what a background command changed after its
        last call, and forget the run."""
        look = self._last_looks.pop(run_id, None)
        if look is not None:
            _ = await look()
        _ = self._seen.pop(run_id, None)

    async def _clear(self, hosts: Iterable[Path]) -> None:
        paths = [str(host) for host in hosts]
        if not paths:
            return

        def work(session: Session) -> None:
            _ = session.exec(delete(StandingChange).where(col(StandingChange.host_path).in_(paths)))

        await in_session(self._engine, work)
