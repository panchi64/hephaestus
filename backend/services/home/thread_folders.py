"""The folders the operator gave a thread from its composer, and what it may do in each."""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path

from sqlalchemy import Engine, delete
from sqlmodel import Session, col, select
from sqlmodel.sql.expression import SelectOfScalar

from core.db import in_session, upsert
from core.exceptions import InvalidInputError, NotFoundError
from models._fields import new_id, utcnow
from models.thread_change import ThreadChange
from models.thread_folder import ThreadFolder
from services.projects.folder_policy import covered, ensure_addable
from services.projects.store import ProjectStore
from services.vm.mounts import MAX_SHARES_ONLINE

from .backend import Mount
from .git_watch import is_bare_repo, is_git_dir_name
from .leases import WriteLeases, place_key
from .paths import Place


@dataclass(frozen=True, slots=True)
class FolderView:
    project_id: str
    root: Path
    #: Its folder in the agent's home, as `~/projects/<slug>`.
    slug: str
    writable: bool


#: The notice telling a running turn of a folder added to its thread.
FOLDER_NOTICE = "folder-added"

#: Folder shares every thread's machine takes: its session, the memory, the drafts and the
#: published library.
BASE_SHARES = 4


def _shares(projects: Iterable[Path]) -> int:
    """The shares projects take: one each, and one for a repository, kept read-only."""
    return sum(1 + (root / ".git").is_dir() for root in projects)


def leaves_room(mounts: Iterable[Mount], project: Path) -> bool:
    """Whether a thread with ``mounts`` can also be lent ``project``. Always so without added
    folders, whose number is what the operator can do something about."""
    held = [m for m in mounts if m.place.kind == "projects"]
    added = sum(m.added for m in held)
    shares = _shares([project, *(m.root for m in held if not m.added)]) + added
    return not added or BASE_SHARES + shares <= MAX_SHARES_ONLINE


def _refuse_past_room(shares: int) -> None:
    if BASE_SHARES + shares > MAX_SHARES_ONLINE:
        raise InvalidInputError(
            "This thread has as many folders as its computer can hold. Remove one first, or "
            + "add a folder that contains them."
        )


class ThreadFolders:
    def __init__(self, db_engine: Engine, projects: ProjectStore, leases: WriteLeases) -> None:
        self._db: Engine = db_engine
        self._projects: ProjectStore = projects
        self._leases: WriteLeases = leases
        #: How often each thread's folders changed in this process.
        self._revisions: Counter[str] = Counter()

    def revision(self, conversation_id: str) -> int:
        """A number that moves when the thread's folders do, so a run knows to read its home
        again."""
        return self._revisions[conversation_id]

    async def access(self, owner_id: str, conversation_id: str) -> dict[str, bool]:
        """The project id of each folder the thread has, and whether it may write there."""
        if not conversation_id:
            return {}

        def work(session: Session) -> dict[str, bool]:
            rows = session.exec(
                select(ThreadFolder)
                .where(ThreadFolder.owner_id == owner_id)
                .where(ThreadFolder.conversation_id == conversation_id)
                .order_by(col(ThreadFolder.created_at))
            ).all()
            return {row.project_id: row.writable for row in rows}

        return await in_session(self._db, work)

    async def list(self, owner_id: str, conversation_id: str) -> list[FolderView]:
        """The thread's folders, oldest first."""
        access = await self.access(owner_id, conversation_id)
        if not access:
            return []
        roots = await self._projects.workspace_roots(owner_id)
        slugs = await self._projects.slugs(owner_id, include_archived=True)
        return [
            FolderView(project_id, roots[project_id], slugs[project_id], writable)
            for project_id, writable in access.items()
            if project_id in roots and project_id in slugs
        ]

    def check(self, path: str) -> Path:
        """The folder ``path`` names, with its links resolved.

        Raises:
            InvalidInputError: It isn't a folder, or is one no thread may be given.
        """
        resolved = self._projects.resolve_root(path)
        ensure_addable(resolved)
        if any(is_git_dir_name(p) for p in resolved.parts) or any(
            is_bare_repo(folder) for folder in (resolved, *resolved.parents)
        ):
            raise InvalidInputError(
                f"{resolved} is a git repository's own data. Add the folder that holds it."
            )
        return resolved

    async def attach(
        self,
        owner_id: str,
        conversation_id: str,
        path: str,
        *,
        writable: bool = True,
        private: bool = False,
        held: Sequence[tuple[Path, bool]] = (),
    ) -> bool:
        """Give the thread a folder until it is removed.

        Args:
            owner_id: The operator.
            conversation_id: The thread.
            path: The folder on the operator's machine.
            writable: Whether the agent may change it.
            private: Whether the thread is in the Private area.
            held: The folders the thread has besides its added ones, as (folder, writable).

        Returns:
            False when a folder the thread already has covers this one. Adding one again
            leaves what the thread may do there alone: only :meth:`set_writable` changes it.

        Raises:
            InvalidInputError: The folder is refused, or overlaps one the thread has.
        """
        resolved = self.check(path)
        mine = await self.list(owner_id, conversation_id)
        if any(f.root == resolved for f in mine):
            return False
        if covered(resolved, writable, [*held, *((f.root, f.writable) for f in mine)]):
            return False
        await self._check_room(owner_id, conversation_id, held, len(mine) + 1)
        project_id = await self._projects.ensure_folder(owner_id, resolved, private=private)

        def work(session: Session) -> None:
            stmt = (
                upsert(self._db, ThreadFolder)
                .values(
                    id=new_id(),
                    owner_id=owner_id,
                    conversation_id=conversation_id,
                    project_id=project_id,
                    writable=writable,
                    created_at=utcnow(),
                )
                .on_conflict_do_nothing(
                    index_elements=["owner_id", "conversation_id", "project_id"]
                )
            )
            _ = session.exec(stmt)

        await in_session(self._db, work)
        self._revisions[conversation_id] += 1
        return True

    def vet(
        self, wanted: Sequence[tuple[str, bool]], held: Sequence[tuple[Path, bool]] = ()
    ) -> list[Path]:
        """The folders of ``wanted`` a thread not created yet would take, leaving out those
        another covers.

        Raises:
            InvalidInputError: One is refused, two overlap, or there are too many.
        """
        taken = list(held)
        for path, writable in wanted:
            resolved = self.check(path)
            if not covered(resolved, writable, taken):
                taken.append((resolved, writable))
        new = [root for root, _ in taken[len(held) :]]
        _refuse_past_room(_shares(root for root, _ in held) + len(new))
        return new

    async def _check_room(
        self,
        owner_id: str,
        conversation_id: str,
        held: Sequence[tuple[Path, bool]],
        added: int,
    ) -> None:
        roots = await self._projects.workspace_roots(owner_id)
        mine = await self.access(owner_id, conversation_id)
        leases = await self._leases.held(owner_id, conversation_id)
        leased = [
            roots[project_id]
            for project_id, slug in (await self._projects.slugs(owner_id)).items()
            if place_key(Place("projects", slug)) in leases and project_id not in mine
        ]
        others = {*leased, *(root for root, _ in held)}
        _refuse_past_room(_shares(others) + added)

    async def set_writable(
        self, owner_id: str, conversation_id: str, project_id: str, writable: bool
    ) -> None:
        """Raises ``NotFoundError`` when the thread doesn't have the folder."""

        def work(session: Session) -> bool:
            row = session.exec(self._one(owner_id, conversation_id, project_id)).first()
            if row is None:
                return False
            row.writable = writable
            session.add(row)
            return True

        if not await in_session(self._db, work):
            raise NotFoundError("folder not found")
        if not writable:
            await self._release(owner_id, conversation_id, project_id)
        self._revisions[conversation_id] += 1

    async def detach(self, owner_id: str, conversation_id: str, project_id: str) -> None:
        """Take the folder from the thread. Its row stays while the thread does, so changes the
        thread made there can still be put back."""

        def work(session: Session) -> bool:
            row = session.exec(self._one(owner_id, conversation_id, project_id)).first()
            if row is None:
                return False
            session.delete(row)
            return True

        if not await in_session(self._db, work):
            raise NotFoundError("folder not found")
        await self._release(owner_id, conversation_id, project_id)
        self._revisions[conversation_id] += 1

    async def threads_deleted(
        self, owner_id: str, thread_ids: Collection[str], _private: frozenset[str]
    ) -> None:
        """Forget deleted threads' folders, and the one-offs no thread has or changed."""

        def work(session: Session) -> set[str]:
            _ = session.exec(
                delete(ThreadFolder)
                .where(col(ThreadFolder.owner_id) == owner_id)
                .where(col(ThreadFolder.conversation_id).in_(thread_ids))
            )
            used = set(session.exec(select(ThreadFolder.project_id)).all())
            return used | set(session.exec(select(ThreadChange.project_id)).all())

        used = await in_session(self._db, work)
        for thread_id in thread_ids:
            _ = self._revisions.pop(thread_id, None)
        for project_id in await self._projects.one_off_ids(owner_id) - used:
            await self._projects.delete(owner_id, project_id)

    async def _release(self, owner_id: str, conversation_id: str, project_id: str) -> None:
        slug = (await self._projects.slugs(owner_id, include_archived=True)).get(project_id)
        if slug:
            await self._leases.release(owner_id, conversation_id, Place("projects", slug))

    @staticmethod
    def _one(owner_id: str, conversation_id: str, project_id: str) -> SelectOfScalar[ThreadFolder]:
        return (
            select(ThreadFolder)
            .where(ThreadFolder.owner_id == owner_id)
            .where(ThreadFolder.conversation_id == conversation_id)
            .where(ThreadFolder.project_id == project_id)
        )
