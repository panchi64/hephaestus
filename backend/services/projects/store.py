"""The project catalog: CRUD, the active selection, and the git probe.

**Null means unfiled, and unfiled is visible everywhere.** `visible_project_ids` is the
one place the scope rule lives; every filtered query reads it:

    visible   = unfiled  ∪  the active project
    invisible = every other project

Existing rows are all unfiled, so activating a project only adds to what the operator
sees. A project chat must reach the general memory, and must not reach another project's
notes.

**The path is sealed; the git facts are not.** A directory path names the operator's
clients, so `root_path_enc` is vault-sealed. Repo status is re-probed on every read.

**`probe` never mutates.** `git init` is a separate, explicitly confirmed act
(`services/projects/worktree.py`).
"""

from __future__ import annotations

import asyncio
import contextlib
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from sqlalchemy import ColumnElement, Engine, Table, delete, or_, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, SQLModel, col, select

from core.callbacks import Callbacks
from core.db import in_session
from core.exceptions import InvalidInputError, NotFoundError
from core.vault import Vault
from models._discovery import import_all_models
from models._fields import utcnow
from models.project import Project
from models.thread_change import ThreadChange
from models.thread_folder import ThreadFolder
from models.thread_worktree import ThreadWorktree
from services.projects.repo import run_git
from services.settings_store import ACTIVE_PROJECT_KEY, SettingsStore

from .folder_policy import nests
from .slugs import slug_for

#: How many times a registration picks a slug before a clash is reported.
_SLUG_ATTEMPTS = 3

#: Rows of a deleted project that go with it rather than being unfiled: a worktree, a
#: recorded change or a thread's access to a gone project is of no use.
_DROPPED_WITH_PROJECT = (ThreadWorktree, ThreadChange, ThreadFolder)

#: What a one-off folder added from a private thread is called, since a name is not sealed.
_NEUTRAL_NAME = "folder"


def scoped_tables() -> list[Table]:
    """Every table whose rows are unfiled when their project is deleted.

    Read off the schema rather than listed, so a feature's own `project_id` table can't be
    forgotten and orphaned on the next delete."""
    import_all_models()
    dropped = {model.__tablename__ for model in _DROPPED_WITH_PROJECT}
    return [
        table
        for table in SQLModel.metadata.sorted_tables
        if "project_id" in table.c and table.name not in dropped
    ]


def visible_project_ids(active: str | None) -> tuple[str | None, ...]:
    """The project ids a query may return rows for: unfiled, plus the active project."""
    return (None,) if active is None else (None, active)


def project_clause(
    column: str | None, visible: tuple[str | None, ...] | None
) -> ColumnElement[bool] | None:
    """The scope rule as one SQL clause, or ``None`` for no filtering at all.

    SQL ``IN`` never matches NULL, so ``column.in_(visible)`` would silently drop every
    unfiled row, which includes all history that predates projects. Scoped queries use this
    instead of their own ``WHERE``.

    ``visible=None`` is the ALL PROJECTS scope and gets no clause.
    """
    if visible is None:
        return None
    filed = [pid for pid in visible if pid is not None]
    field = col(column)
    unfiled = field.is_(None)
    return unfiled if not filed else or_(unfiled, field.in_(filed))


@dataclass(frozen=True)
class RepoProbe:
    """What a directory actually is, right now. Re-read on every listing."""

    exists: bool
    is_git_repo: bool
    # None when the path is not a repo; 0 is a clean tree.
    uncommitted_changes: int | None = None
    current_branch: str | None = None


@dataclass(frozen=True)
class ProjectView:
    id: str
    name: str
    #: The project's folder in the agent's home, as `~/projects/<slug>`.
    slug: str
    root_path: str
    git_initialized: bool
    base_ref: str
    archived: bool
    created_at: datetime
    last_opened_at: datetime
    probe: RepoProbe
    #: A folder given to single threads, which no project listing shows.
    one_off: bool = False

    @property
    def label(self) -> str:
        """What to call it: a one-off's row may carry a neutral name."""
        return Path(self.root_path).name if self.one_off else self.name


async def probe_repo(root: Path) -> RepoProbe:
    if not root.is_dir():
        return RepoProbe(exists=False, is_git_repo=False)
    code, _, _ = await run_git(root, "rev-parse", "--is-inside-work-tree")
    if code != 0:
        return RepoProbe(exists=True, is_git_repo=False)
    _, status, _ = await run_git(root, "status", "--porcelain")
    _, branch, _ = await run_git(root, "rev-parse", "--abbrev-ref", "HEAD")
    changed = len([line for line in status.splitlines() if line.strip()])
    return RepoProbe(
        exists=True,
        is_git_repo=True,
        uncommitted_changes=changed,
        current_branch=branch.strip() or None,
    )


class ProjectStore:
    """Owner-scoped project catalog. Vault-sealed paths; the active selection is a
    preference, not session state, so it survives a reload and a lock."""

    def __init__(
        self,
        db_engine: Engine,
        vault: Vault,
        settings: SettingsStore,
        *,
        data_dir: Path | None = None,
    ) -> None:
        """``data_dir`` is Hephaestus's own data, which no project may hold or sit in."""
        self._db: Engine = db_engine
        self._vault: Vault = vault
        self._settings: SettingsStore = settings
        self._data_dir: Path | None = data_dir.resolve() if data_dir is not None else None
        # owner -> {project id: directory}, most recently opened first: the memoised
        # `workspace_roots` answer, cleared by `_forget` and on lock so decrypted paths
        # never outlive the key.
        self._roots: dict[str, dict[str, Path]] = {}
        vault.register_on_lock(self._roots.clear)
        # owner -> {project id: (slug, archived)}, cleared by the same writes and on lock.
        self._slugs: dict[str, dict[str, tuple[str, bool]]] = {}
        vault.register_on_lock(self._slugs.clear)
        # owner -> the count of `_forget` calls, so a read one overtook is not memoised.
        self._generations: dict[str, int] = {}
        self._scope_listeners: Callbacks[()] = Callbacks("the project scope changed")

    def on_scope_change(self, listener: Callable[[], None]) -> None:
        """Call ``listener`` when which project is active changed, or a deleted one left what
        was filed in it unfiled."""
        self._scope_listeners.add(listener)

    @property
    def engine(self) -> Engine:
        return self._db

    @property
    def vault(self) -> Vault:
        """The vault that seals project paths."""
        return self._vault

    async def _view(self, row: Project) -> ProjectView:
        root = Path(self._vault.decrypt_str(row.root_path_enc))
        return ProjectView(
            id=row.id,
            name=row.name,
            slug=row.slug,
            root_path=str(root),
            git_initialized=row.git_initialized,
            base_ref=row.base_ref,
            archived=row.archived,
            created_at=row.created_at,
            last_opened_at=row.last_opened_at,
            probe=await probe_repo(root),
            one_off=row.one_off,
        )

    async def list(
        self, owner_id: str, *, include_archived: bool = False, include_one_off: bool = False
    ) -> list[ProjectView]:
        """The operator's projects, most recently opened first. ``include_one_off`` adds the
        folders given to single threads, for a caller naming where a change landed."""

        def work(session: Session) -> list[Project]:
            query = select(Project).where(Project.owner_id == owner_id)
            if not include_one_off:
                query = query.where(col(Project.one_off).is_(False))
            if not include_archived:
                query = query.where(col(Project.archived).is_(False))
            return list(session.exec(query.order_by(col(Project.last_opened_at).desc())).all())

        rows = await in_session(self._db, work)
        # Probes shell out, so run them concurrently.
        return list(await asyncio.gather(*(self._view(row) for row in rows)))

    async def get(self, owner_id: str, project_id: str) -> ProjectView:
        return await self._view(await self._row(owner_id, project_id))

    async def _row(self, owner_id: str, project_id: str) -> Project:
        def work(session: Session) -> Project | None:
            row = session.get(Project, project_id)
            return row if row is not None and row.owner_id == owner_id else None

        row = await in_session(self._db, work)
        if row is None:
            raise NotFoundError("project not found")
        return row

    async def create(self, owner_id: str, name: str, root_path: str) -> ProjectView:
        resolved = self.resolve_root(root_path)
        existing = await self._row_at(owner_id, resolved)
        if existing is not None and existing.one_off:
            label = name.strip() or resolved.name
            return await self.update(owner_id, existing.id, name=label, one_off=False)
        return await self._insert(owner_id, name, resolved)

    async def _insert(
        self, owner_id: str, name: str, resolved: Path, *, one_off: bool = False
    ) -> ProjectView:
        sealed = self._vault.encrypt_str(str(resolved))

        def work(session: Session) -> Project:
            taken = session.exec(select(Project.slug).where(Project.owner_id == owner_id)).all()
            label = name.strip() or resolved.name
            row = Project(
                owner_id=owner_id,
                name=label,
                slug=slug_for(label, set(taken)),
                root_path_enc=sealed,
                one_off=one_off,
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            return row

        # Two registrations can read the same taken slugs; the unique constraint refuses
        # the second, which then picks again.
        for _ in range(_SLUG_ATTEMPTS - 1):
            with contextlib.suppress(IntegrityError):
                created = await in_session(self._db, work)
                break
        else:
            created = await in_session(self._db, work)
        self._forget(owner_id)
        return await self._view(created)

    def resolve_root(self, root_path: str) -> Path:
        """The absolute, symlink-resolved directory a caller named, or a refusal.

        Shared with :meth:`ensure_for_path` so two spellings of one directory (symlink,
        trailing slash, ``~``) do not file as two projects.
        """
        root = Path(root_path).expanduser()
        if not root.is_absolute():
            # A relative path would resolve against the server's cwd.
            raise InvalidInputError("Enter the folder's full path.")
        if not root.is_dir():
            raise InvalidInputError(f"There's no folder at {root}.")
        resolved = root.resolve()
        data = self._data_dir
        if data is not None and (nests(resolved, data) or nests(data, resolved)):
            # Its files would reach the agent's computer, the vault and Private area with them.
            raise InvalidInputError(f"{resolved} holds Hephaestus's own data, so it can't be used.")
        return resolved

    async def ensure_for_path(self, owner_id: str, root_path: str) -> ProjectView:
        """The project for this directory, creating one the first time it is used.

        Any directory is a project, named after itself, with whatever git facts it has.

        Matching is on the decrypted path: sealing is randomised, so comparing ciphertext
        would create a second row for the same directory. The backup importer resolves the
        ``root_path_enc`` natural key the same way.

        An archived match is unarchived, since pointing at the directory again says the
        operator works there and returning it archived would leave a session in a project
        their listing hides.

        Creating a row is all this does to the directory; whether it is a repository is read
        (:func:`probe_repo`), and ``git init`` stays a separate confirmed act. A one-off
        folder pointed at here becomes an ordinary project.
        """
        resolved = self.resolve_root(root_path)
        existing = await self._row_at(owner_id, resolved)
        if existing is None:
            return await self._insert(owner_id, resolved.name, resolved)
        if existing.one_off:
            return await self.update(
                owner_id, existing.id, name=resolved.name, archived=False, one_off=False
            )
        if existing.archived:
            return await self.update(owner_id, existing.id, archived=False)
        return await self._view(existing)

    async def ensure_folder(self, owner_id: str, resolved: Path, *, private: bool) -> str:
        """The id of the project row for a folder given to one thread: the one already there,
        or a one-off that no listing shows. ``private`` keeps the folder's name out of the
        row, whose name and slug are not sealed."""
        existing = await self._row_at(owner_id, resolved)
        if existing is not None:
            return existing.id
        name = _NEUTRAL_NAME if private else resolved.name
        return (await self._insert(owner_id, name, resolved, one_off=True)).id

    async def one_off_ids(self, owner_id: str) -> set[str]:
        """The rows that are folders of single threads rather than projects."""

        def work(session: Session) -> set[str]:
            query = select(Project.id).where(Project.owner_id == owner_id)
            return set(session.exec(query.where(col(Project.one_off).is_(True))).all())

        return await in_session(self._db, work)

    async def _row_at(self, owner_id: str, resolved: Path) -> Project | None:
        def find(session: Session) -> Project | None:
            rows = session.exec(select(Project).where(Project.owner_id == owner_id)).all()
            target = str(resolved)
            return next(
                (r for r in rows if self._vault.decrypt_str(r.root_path_enc) == target), None
            )

        return await in_session(self._db, find)

    async def workspace_roots(self, owner_id: str) -> dict[str, Path]:
        """Each project id mapped to its directory, most recently opened first.

        Cheaper than :meth:`list`: no git probe, which would put one subprocess per project
        behind every thread-list refresh and every file-path click.

        Insertion order is load-bearing: opening a path the model named searches these
        directories in order, and the most recently used is the likeliest.

        **Memoised, because every read of the thread list asks for it.** The memo
        is dropped by every write through this store (:meth:`_forget`) and by a vault lock;
        only writes that bypass the store (the backup importer) can leave it stale.
        """
        cached = self._roots.get(owner_id)
        if cached is not None:
            return dict(cached)  # a copy, so a caller's mutation cannot edit the memo

        def work(session: Session) -> list[Project]:
            query = select(Project).where(Project.owner_id == owner_id)
            return list(session.exec(query.order_by(col(Project.last_opened_at).desc())).all())

        generation = self._generations.get(owner_id, 0)
        rows = await in_session(self._db, work)
        roots = {row.id: Path(self._vault.decrypt_str(row.root_path_enc)) for row in rows}
        if self._generations.get(owner_id, 0) == generation:
            self._roots[owner_id] = roots
        return dict(roots)

    async def slugs(self, owner_id: str, *, include_archived: bool = False) -> dict[str, str]:
        """Each live project's id mapped to its folder name in the agent's home,
        ``~/projects/<slug>``. An archived project is in the home only of a thread the
        operator added its folder to, which is what ``include_archived`` is for."""
        cached = self._slugs.get(owner_id)
        if cached is None:

            def work(session: Session) -> list[tuple[str, str, bool]]:
                query = select(Project.id, Project.slug, Project.archived)
                return list(session.exec(query.where(Project.owner_id == owner_id)).all())

            generation = self._generations.get(owner_id, 0)
            cached = {pid: (slug, gone) for pid, slug, gone in await in_session(self._db, work)}
            if self._generations.get(owner_id, 0) == generation:
                self._slugs[owner_id] = cached
        return {pid: slug for pid, (slug, gone) in cached.items() if include_archived or not gone}

    def _forget(self, owner_id: str) -> None:
        """Drop this owner's memoised roots and slugs; called by every write that can change
        them, including :meth:`activate`, whose ``last_opened_at`` touch reorders the roots."""
        self._generations[owner_id] = self._generations.get(owner_id, 0) + 1
        _ = self._roots.pop(owner_id, None)
        _ = self._slugs.pop(owner_id, None)

    async def workspace_names(self, owner_id: str) -> dict[str, str]:
        """Each project id mapped to the **basename** of its directory.

        What the sidebar groups worktree threads under; not the full path, which would
        display the operator's clients across the always-visible rail.
        """
        return {pid: root.name for pid, root in (await self.workspace_roots(owner_id)).items()}

    async def update(
        self,
        owner_id: str,
        project_id: str,
        *,
        name: str | None = None,
        base_ref: str | None = None,
        archived: bool | None = None,
        git_initialized: bool | None = None,
        one_off: bool | None = None,
    ) -> ProjectView:
        row = await self._row(owner_id, project_id)

        def work(session: Session) -> Project:
            stored = session.get(Project, row.id)
            assert stored is not None  # _row already proved ownership in this process
            if name is not None:
                stored.name = name
            if base_ref is not None:
                stored.base_ref = base_ref
            if archived is not None:
                stored.archived = archived
            if git_initialized is not None:
                stored.git_initialized = git_initialized
            if one_off is not None:
                stored.one_off = one_off
            session.add(stored)
            session.commit()
            session.refresh(stored)
            return stored

        updated = await in_session(self._db, work)
        self._forget(owner_id)
        return await self._view(updated)

    async def delete(self, owner_id: str, project_id: str) -> None:
        """Remove the project and **unfile everything that was in it**.

        A deleted id can never be active again, so rows left pointing at it would vanish
        from every listing; the operator deleted a label, not their conversations.
        """
        row = await self._row(owner_id, project_id)

        def work(session: Session) -> None:
            for table in scoped_tables():
                _ = session.exec(
                    update(table).where(table.c.project_id == row.id).values(project_id=None)
                )
            for gone in _DROPPED_WITH_PROJECT:
                _ = session.exec(delete(gone).where(col(gone.project_id) == row.id))
            stored = session.get(Project, row.id)
            if stored is not None:
                session.delete(stored)
            session.commit()

        await in_session(self._db, work)
        self._forget(owner_id)
        # Deleting the active project leaves nothing active rather than a dangling id.
        if await self.active_id(owner_id) == project_id:
            await self.activate(owner_id, None)
        else:
            self._scope_listeners.fire()

    async def active_id(self, owner_id: str) -> str | None:
        value = await self._settings.get(owner_id, ACTIVE_PROJECT_KEY)
        return value or None

    async def activate(self, owner_id: str, project_id: str | None) -> None:
        if project_id is not None:
            _ = await self._row(owner_id, project_id)  # 404 rather than a dangling selection

            def touch(session: Session) -> None:
                stored = session.get(Project, project_id)
                if stored is not None:
                    stored.last_opened_at = utcnow()
                    session.add(stored)
                    session.commit()

            await in_session(self._db, touch)
            self._forget(owner_id)  # `last_opened_at` moved: the map's order changed
        await self._settings.set(owner_id, ACTIVE_PROJECT_KEY, project_id or "")
        self._scope_listeners.fire()

    async def root_path(self, owner_id: str, project_id: str) -> Path:
        """The decrypted host root, so nothing else needs to know the column is sealed."""
        row = await self._row(owner_id, project_id)
        return Path(self._vault.decrypt_str(row.root_path_enc))
