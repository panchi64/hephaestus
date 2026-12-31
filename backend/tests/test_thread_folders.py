"""Folders the operator adds to a thread: who sees them, what may be written, what is kept."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from pydantic_ai import ApprovalRequired, ModelRetry, ToolFailed
from sqlalchemy import Engine
from sqlmodel import Session

from core.container import ServiceContainer
from core.exceptions import InvalidInputError, NotFoundError
from models.project import Project
from models.thread_change import ThreadChange
from services.home.checkpoints import Checkpoints, turn_store
from services.home.command_changes import snapshot
from services.home.git_watch import is_bare_repo
from services.home.leases import WriteLeases
from services.home.paths import Place
from services.home.thread_folders import BASE_SHARES, ThreadFolders
from services.projects.store import ProjectStore
from services.vm.mounts import MAX_SHARES_ONLINE
from tests.files_support import call_files, project_caps, run_deps
from tools.deps import PromptContextRequest
from tools.home import resolve_run_home, unmounted_project
from tools.projects import projects_context

OWNER = "operator"
THREAD = "conv-1"
PHOTOS = Place("projects", "photos")


async def _world(tmp_path: Path) -> tuple[ServiceContainer, ThreadFolders, Path]:
    caps, _ = await project_caps(tmp_path)
    store = caps.get(ProjectStore)
    folders = ThreadFolders(store.engine, store, caps.get(WriteLeases))
    caps.add(folders)
    photos = tmp_path / "photos"
    photos.mkdir()
    _ = (photos / "a.txt").write_text("a\n")
    return caps, folders, photos


async def _only(folders: ThreadFolders) -> str:
    return next(iter(await folders.access(OWNER, THREAD)))


def _engine(caps: ServiceContainer) -> Engine:
    return caps.get(ProjectStore).engine


async def _context(caps: ServiceContainer, thread: str) -> str:
    return await projects_context(
        PromptContextRequest(
            caps=caps,
            owner_id=OWNER,
            conversation_id=thread,
            project_id=None,
            worktree=False,
            workspace_key=thread,
        )
    )


async def test_an_added_folder_is_mounted_for_its_thread_alone(tmp_path: Path) -> None:
    caps, folders, photos = await _world(tmp_path)
    assert await folders.attach(OWNER, THREAD, str(photos))
    mine = await resolve_run_home(run_deps(caps))
    other = await resolve_run_home(run_deps(caps, "conv-2"))
    assert mine is not None and other is not None
    mount = mine.mount(PHOTOS)
    assert mount is not None and mount.writable and mount.root == photos
    assert other.mount(PHOTOS) is None
    # Nor can the other thread ask for it by its name.
    assert await unmounted_project(run_deps(caps, "conv-2"), other, f"{PHOTOS.path}/a.txt") is None
    assert PHOTOS.path in await _context(caps, THREAD)
    assert PHOTOS.path not in await _context(caps, "conv-2")


async def test_a_running_turn_sees_folders_change(tmp_path: Path) -> None:
    caps, folders, photos = await _world(tmp_path)
    deps = run_deps(caps)
    before = await resolve_run_home(deps)
    assert before is not None and before.mount(PHOTOS) is None
    assert await resolve_run_home(deps) is before
    _ = await folders.attach(OWNER, THREAD, str(photos))
    after = await resolve_run_home(deps)
    assert after is not None and after.mount(PHOTOS) is not None
    await folders.detach(OWNER, THREAD, await _only(folders))
    gone = await resolve_run_home(deps)
    assert gone is not None and gone.mount(PHOTOS) is None


async def test_a_run_in_a_worktree_does_not_get_them(tmp_path: Path) -> None:
    caps, folders, photos = await _world(tmp_path)
    _ = await folders.attach(OWNER, THREAD, str(photos))
    deps = run_deps(caps)
    deps.worktree = True
    home = await resolve_run_home(deps)
    assert home is not None and home.mount(PHOTOS) is None


async def test_read_only_refuses_a_write_even_once_approved(tmp_path: Path) -> None:
    caps, folders, photos = await _world(tmp_path)
    _ = await folders.attach(OWNER, THREAD, str(photos), writable=False)
    await caps.get(WriteLeases).lease(OWNER, THREAD, PHOTOS)
    args: dict[str, object] = {"path": f"{PHOTOS.path}/new.txt", "content": "x"}
    for approved in (False, True):
        with pytest.raises(ToolFailed, match="read only"):
            _ = await call_files(caps, "write_file", args, approved=approved)
    assert not (photos / "new.txt").exists()


async def test_a_writable_folder_is_written_without_asking(tmp_path: Path) -> None:
    caps, folders, photos = await _world(tmp_path)
    _ = await folders.attach(OWNER, THREAD, str(photos))
    args: dict[str, object] = {"path": f"{PHOTOS.path}/new.txt", "content": "x"}
    _ = await call_files(caps, "write_file", args, approved=False)
    assert (photos / "new.txt").read_text() == "x"


async def test_removing_or_lowering_a_folder_drops_its_lease(tmp_path: Path) -> None:
    caps, folders, photos = await _world(tmp_path)
    leases = caps.get(WriteLeases)
    _ = await folders.attach(OWNER, THREAD, str(photos))
    project_id = await _only(folders)
    await leases.lease(OWNER, THREAD, PHOTOS)
    await folders.set_writable(OWNER, THREAD, project_id, False)
    assert await leases.held(OWNER, THREAD) == set()
    await leases.lease(OWNER, THREAD, PHOTOS)
    await folders.detach(OWNER, THREAD, project_id)
    home = await resolve_run_home(run_deps(caps))
    assert home is not None and home.mount(PHOTOS) is None
    with pytest.raises(NotFoundError):
        await folders.detach(OWNER, THREAD, project_id)


async def test_a_real_project_still_asks(tmp_path: Path) -> None:
    caps, _, _ = await _world(tmp_path)
    args: dict[str, object] = {"path": "~/projects/api/new.txt", "content": "x"}
    with pytest.raises(ApprovalRequired):
        _ = await call_files(caps, "write_file", args, approved=False)


async def test_an_added_folder_is_never_snapshotted(tmp_path: Path) -> None:
    caps, folders, photos = await _world(tmp_path)
    _ = await folders.attach(OWNER, THREAD, str(photos))
    home = await resolve_run_home(run_deps(caps))
    assert home is not None
    mount = home.mount(PHOTOS)
    assert mount is not None and turn_store(mount) is None
    assert await snapshot(Checkpoints(tmp_path / "checkpoints"), [mount]) == {}


async def test_no_listing_shows_it_until_it_is_added_as_a_project(tmp_path: Path) -> None:
    caps, folders, photos = await _world(tmp_path)
    store = caps.get(ProjectStore)
    _ = await folders.attach(OWNER, THREAD, str(photos), private=True)
    assert [p.name for p in await store.list(OWNER)] == ["api"]
    hidden = [p for p in await store.list(OWNER, include_one_off=True) if p.name != "api"]
    # A name and a slug are not sealed, so a private thread's say nothing.
    assert [(p.name, p.slug) for p in hidden] == [("folder", "folder")]
    promoted = await store.ensure_for_path(OWNER, str(photos))
    assert promoted.id == hidden[0].id and promoted.name == "photos"
    assert {p.name for p in await store.list(OWNER)} == {"api", "photos"}


async def test_adding_what_the_thread_has_changes_nothing(tmp_path: Path) -> None:
    _, folders, photos = await _world(tmp_path)
    (photos / "2024").mkdir()
    assert await folders.attach(OWNER, THREAD, str(photos))
    assert not await folders.attach(OWNER, THREAD, str(photos))
    assert not await folders.attach(OWNER, THREAD, str(photos / "2024"))
    with pytest.raises(InvalidInputError):
        _ = await folders.attach(OWNER, THREAD, str(photos / "2024"), writable=False)
    # Nor does adding a read-only folder again open it up.
    await folders.set_writable(OWNER, THREAD, await _only(folders), False)
    assert not await folders.attach(OWNER, THREAD, str(photos))
    assert list((await folders.access(OWNER, THREAD)).values()) == [False]


async def test_an_archived_projects_folder_is_mounted_and_stays_archived(tmp_path: Path) -> None:
    caps, folders, photos = await _world(tmp_path)
    store = caps.get(ProjectStore)
    project = await store.create(OWNER, "Photos", str(photos))
    _ = await store.update(OWNER, project.id, archived=True)
    assert await folders.attach(OWNER, THREAD, str(photos))
    home = await resolve_run_home(run_deps(caps))
    assert home is not None and home.mount(PHOTOS) is not None
    assert [f.project_id for f in await folders.list(OWNER, THREAD)] == [project.id]
    await folders.detach(OWNER, THREAD, project.id)
    assert (await store.get(OWNER, project.id)).archived


async def test_a_lease_that_would_not_fit_is_refused_before_asking(tmp_path: Path) -> None:
    caps, folders, _ = await _world(tmp_path)
    for i in range(MAX_SHARES_ONLINE - BASE_SHARES):
        (tmp_path / f"f{i}").mkdir()
        _ = await folders.attach(OWNER, THREAD, str(tmp_path / f"f{i}"))
    args: dict[str, object] = {"path": "~/projects/api/new.txt", "content": "x"}
    with pytest.raises(ToolFailed, match="no room"):
        _ = await call_files(caps, "write_file", args, approved=False)


@pytest.mark.parametrize("last", ["HEAD", "objects/x", "refs/x"])
async def test_the_file_tools_cannot_put_a_bare_repository_together(
    tmp_path: Path, last: str
) -> None:
    caps, folders, photos = await _world(tmp_path)
    _ = await folders.attach(OWNER, THREAD, str(photos))
    parts = ["config", *(p for p in ("HEAD", "objects/x", "refs/x") if p != last)]
    for name in parts:
        args: dict[str, object] = {"path": f"{PHOTOS.path}/x/{name}", "content": "x"}
        _ = await call_files(caps, "write_file", args)
    with pytest.raises((ToolFailed, ModelRetry)):
        _ = await call_files(
            caps, "write_file", {"path": f"{PHOTOS.path}/x/{last}", "content": "x"}
        )
    assert (photos / "x" / "config").is_file() and not is_bare_repo(photos / "x")


async def test_the_file_tools_leave_a_bare_repository_alone(tmp_path: Path) -> None:
    caps, folders, photos = await _world(tmp_path)
    mirror = photos / "mirror.git"
    _ = subprocess.run(["git", "init", "-q", "--bare", str(mirror)], check=True)
    before = (mirror / "config").read_text()
    _ = await folders.attach(OWNER, THREAD, str(photos))
    for name in ("config", "hooks/post-receive"):
        args: dict[str, object] = {"path": f"{PHOTOS.path}/mirror.git/{name}", "content": "x"}
        with pytest.raises((ToolFailed, ModelRetry), match="read-only"):
            _ = await call_files(caps, "write_file", args)
    assert (mirror / "config").read_text() == before
    for own in (mirror, mirror / "objects"):
        with pytest.raises(InvalidInputError, match="own data"):
            _ = await folders.attach(OWNER, "conv-3", str(own))


async def test_a_link_to_a_refused_folder_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, folders, _ = await _world(tmp_path)
    keys = tmp_path / "home" / ".ssh"
    keys.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    link = tmp_path / "innocent"
    link.symlink_to(keys)
    with pytest.raises(InvalidInputError):
        _ = await folders.attach(OWNER, THREAD, str(link))


async def test_a_deleted_thread_takes_only_folders_nobody_else_used(tmp_path: Path) -> None:
    caps, folders, photos = await _world(tmp_path)
    _ = await folders.attach(OWNER, THREAD, str(photos))
    project_id = await _only(folders)
    change = ThreadChange(
        owner_id=OWNER, conversation_id="conv-2", project_id=project_id, path_enc="x"
    )
    with Session(_engine(caps)) as session:
        session.add(change)
        session.commit()
        session.refresh(change)
    await folders.threads_deleted(OWNER, {THREAD}, frozenset())
    assert await folders.access(OWNER, THREAD) == {}
    with Session(_engine(caps)) as session:
        assert session.get(Project, project_id) is not None
        session.delete(change)
        session.commit()
    await folders.threads_deleted(OWNER, {"conv-2"}, frozenset())
    with Session(_engine(caps)) as session:
        assert session.get(Project, project_id) is None
