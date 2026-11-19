"""Which standing-instruction files hold what the agent left there unapproved
(``models/standing_change.py``), and what each run has seen of them."""

from __future__ import annotations

import hashlib
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine, delete
from sqlmodel import Session, col, select

from core.db import in_session, upsert
from models._fields import utcnow
from models.standing_change import StandingChange

#: What a file looked like to ``os.stat``: inode, size and modification time, or None when
#: it was not there. A changed signature is a changed file, through any name or link.
type Signature = tuple[int, int, int, int] | None


#: Workspaces whose last look is remembered.
_WORKSPACES_KEPT = 512


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


@dataclass(frozen=True, slots=True)
class _Look:
    signatures: dict[Path, Signature]
    #: The workspace's machine was running when this look was taken.
    machine_up: bool


class StandingChanges:
    """Records what the agent left in standing-instruction files without an approval, and
    forgets it once an approved write replaces it."""

    def __init__(self, engine: Engine, *, machine_up: Callable[[str], bool] | None = None) -> None:
        """``machine_up`` says whether a workspace's machine may be running; without one
        (no VM), nothing of the agent's runs between its calls."""
        self._engine: Engine = engine
        self._machine_up: Callable[[str], bool] = machine_up or (lambda _key: False)
        # The digest of the last approved write to each file. In memory: it only has to
        # outlive the call that made the write, so the run's next look doesn't record it.
        self._approved: dict[Path, str] = {}
        # The last look at each workspace's files, oldest first; kept across turns, so a
        # process a turn left running is still caught by the next one.
        self._seen: dict[str, _Look] = {}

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

    def look(
        self, workspace: str, now: Mapping[Path, Signature], *, agent_could_write: bool
    ) -> list[Path]:
        """The files that changed since the last look at ``workspace``'s files while
        something of the agent's could have written them; anything else that changed is
        the operator's, and becomes the baseline unrecorded.

        ``agent_could_write`` covers the time since this look's predecessor up to now; the
        machine running at that earlier look also counts, since what it ran kept going."""
        before = self._seen.pop(workspace, None)
        self._seen[workspace] = _Look(dict(now), machine_up=self._machine_up(workspace))
        if len(self._seen) > _WORKSPACES_KEPT:
            # The oldest workspace's next look becomes a fresh baseline.
            del self._seen[next(iter(self._seen))]
        if before is None or not (agent_could_write or before.machine_up):
            return []
        mine = before.signatures
        return [path for path in {*mine, *now} if mine.get(path) != now.get(path)]

    def machine_up(self, workspace: str) -> bool:
        """Whether ``workspace``'s machine is running, so a process the agent left there
        may still be writing."""
        return self._machine_up(workspace)

    async def _clear(self, hosts: Iterable[Path]) -> None:
        paths = [str(host) for host in hosts]
        if not paths:
            return

        def work(session: Session) -> None:
            _ = session.exec(delete(StandingChange).where(col(StandingChange.host_path).in_(paths)))

        await in_session(self._engine, work)
