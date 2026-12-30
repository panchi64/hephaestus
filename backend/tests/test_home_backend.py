"""The home's files: the library's backend contract, and the containment that is ours."""

from __future__ import annotations

import asyncio
import os
import shutil
import threading
from contextlib import suppress
from pathlib import Path

import pytest
from pydantic_ai.workspaces.conformance import WorkspaceBackendSuite
from pydantic_ai.workspaces.protocol import WorkspaceBackend, WorkspaceReadOnlyError

from services.home.backend import HomeBackend, Mount
from services.home.git_watch import is_bare_repo
from services.home.paths import HOME, SESSION, Place

API = Place("projects", "api")
WEB = Place("projects", "web")


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class TestTheLibrarysContract(WorkspaceBackendSuite):
    """Run from the session folder: the suite needs a writable working directory, and the home's own
    top level is not one."""

    @pytest.fixture
    def backend(self, tmp_path: Path) -> WorkspaceBackend:
        scratch = tmp_path / "scratch"
        scratch.mkdir()
        return HomeBackend(
            [Mount(SESSION, scratch, writable=True)], key="t", working_dir=SESSION.path
        )

    @pytest.fixture
    def can_detect_exit_with_inherited_output_pipes(self) -> bool:
        # The home runs no commands. Upstream's own skip for that sits inside a `finally`
        # that waits 30s for a file no command will ever write.
        return False


def _home(tmp_path: Path) -> tuple[HomeBackend, Path, Path, Path]:
    scratch, api, web = (tmp_path / name for name in ("scratch", "api", "web"))
    for root in (scratch, api, web):
        root.mkdir()
    _ = (api / "README.md").write_text("api\n")
    backend = HomeBackend(
        [
            Mount(SESSION, scratch, writable=True),
            Mount(API, api, writable=True),
            Mount(WEB, web, writable=False),
        ],
        key="t",
    )
    return backend, scratch, api, web


async def test_the_home_lists_its_places(tmp_path: Path) -> None:
    backend, _scratch, _api, _web = _home(tmp_path)
    assert [e.name for e in await backend.list_dir(HOME)] == [
        "session",
        "sessions",
        "memory",
        "skills",
        "agents",
        "plugins",
        "routines",
        "drafts",
        "projects",
        "worktrees",
    ]
    assert [e.name for e in await backend.list_dir("~/projects")] == ["api", "web"]
    assert (await backend.stat("~/projects")).is_dir
    assert await backend.exists("~/projects/api/README.md")
    assert not await backend.exists("~/projects/nope/README.md")


async def test_a_file_lands_in_its_mounts_folder(tmp_path: Path) -> None:
    backend, scratch, api, _web = _home(tmp_path)
    await backend.write_bytes("~/session/notes.md", b"n")
    await backend.write_bytes("~/projects/api/src/x.py", b"x")
    assert (scratch / "notes.md").read_bytes() == b"n"
    assert (api / "src" / "x.py").read_bytes() == b"x"
    listed = await backend.list_dir("~/projects/api")
    project = f"{HOME}/projects/api"
    assert {e.path for e in listed} == {f"{project}/README.md", f"{project}/src"}


async def test_a_read_only_mount_reads_and_refuses_writes(tmp_path: Path) -> None:
    backend, _scratch, _api, web = _home(tmp_path)
    _ = (web / "index.html").write_text("<p>")
    assert await backend.read_bytes("~/projects/web/index.html") == b"<p>"
    with pytest.raises(WorkspaceReadOnlyError):
        await backend.write_bytes("~/projects/web/index.html", b"x")
    with pytest.raises(WorkspaceReadOnlyError):
        await backend.remove("~/projects/web/index.html")
    with pytest.raises(WorkspaceReadOnlyError):
        await backend.make_dir("~/projects/web/new")


async def test_a_symlink_out_of_its_mount_is_refused(tmp_path: Path) -> None:
    backend, scratch, api, _web = _home(tmp_path)
    secret = tmp_path / "secret.txt"
    _ = secret.write_text("operator's")
    os.symlink(secret, scratch / "leak")
    os.symlink(api, scratch / "into-api")
    with pytest.raises(PermissionError):
        _ = await backend.read_bytes("~/session/leak")
    with pytest.raises(PermissionError):
        await backend.write_bytes("~/session/leak", b"overwritten")
    # Another mount's folder is still outside this one.
    with pytest.raises(PermissionError):
        _ = await backend.read_bytes("~/session/into-api/README.md")
    with pytest.raises(PermissionError):
        await backend.make_dir("~/session/into-api/x")
    with pytest.raises(PermissionError):
        _ = await backend.list_dir("~/session/into-api")
    assert secret.read_text() == "operator's"


async def test_no_link_is_followed_even_one_inside_its_mount(tmp_path: Path) -> None:
    # A link inside can be swapped for one outside between any two calls.
    backend, _scratch, api, _web = _home(tmp_path)
    os.symlink(api / "README.md", api / "LINK.md")
    assert await backend.realpath("~/projects/api/LINK.md") == f"{HOME}/projects/api/LINK.md"
    with pytest.raises(PermissionError):
        _ = await backend.read_bytes("~/projects/api/LINK.md")
    entry = await backend.stat("~/projects/api/LINK.md")
    assert (entry.is_dir, entry.size) == (False, None)
    await backend.remove("~/projects/api/LINK.md")
    assert (api / "README.md").read_text() == "api\n"


async def test_a_folder_swapped_for_a_link_mid_use_never_reaches_the_host(tmp_path: Path) -> None:
    backend, scratch, _api, _web = _home(tmp_path)
    outside = tmp_path / "outside"
    outside.mkdir()
    _ = (outside / "x").write_text("host secret")
    stop = threading.Event()
    swaps: list[int] = []

    def clear(path: Path) -> None:
        if path.is_symlink():
            path.unlink(missing_ok=True)
        elif path.is_dir():
            shutil.rmtree(path, ignore_errors=True)

    def swap() -> None:
        # The backend may recreate `d` mid-swap; a collision skips one round, never the race.
        real, parked = scratch / "d", scratch / "d.real"
        while not stop.is_set():
            with suppress(OSError):
                real.mkdir(exist_ok=True)
                _ = (real / "x").write_text("vm")
                _ = real.rename(parked)
                real.symlink_to(outside)
                swaps.append(1)
            clear(real)
            clear(parked)

    swapper = threading.Thread(target=swap)
    swapper.start()
    try:
        for _ in range(300):
            with suppress(OSError):
                assert await backend.read_bytes("~/session/d/x") != b"host secret"
            with suppress(OSError):
                await backend.write_bytes("~/session/d/x", b"overwritten")
    finally:
        stop.set()
        swapper.join()
    assert swaps
    assert (outside / "x").read_text() == "host secret"


async def test_the_homes_own_folders_cannot_be_removed_or_written(tmp_path: Path) -> None:
    backend, _scratch, _api, _web = _home(tmp_path)
    with pytest.raises(ValueError):
        await backend.remove("~/projects")
    with pytest.raises(ValueError):
        await backend.remove("~/projects/api")
    with pytest.raises(IsADirectoryError):
        await backend.write_bytes("~/projects", b"x")
    with pytest.raises(IsADirectoryError):
        _ = await backend.read_bytes(HOME)


@pytest.mark.parametrize(
    "spelled", ["refs", "Refs", "ref\u017f", "REF\u017f", "re\u200cfs", "\ufeffrefs", "refs\u2060"]
)
async def test_a_part_spelled_as_a_mac_would_read_it_still_counts(
    tmp_path: Path, spelled: str
) -> None:
    backend, scratch, api, _web = _home(tmp_path)
    (api / "x" / "objects").mkdir(parents=True)
    _ = (api / "x" / "HEAD").write_text("ref: refs/heads/main\n")
    with pytest.raises(WorkspaceReadOnlyError, match="bare git repository"):
        await backend.make_dir(f"{API.path}/x/{spelled}")
    assert not (api / "x" / spelled).exists()
    for history in (".hi\u017ftory", ".hi\u200cstory"):
        with pytest.raises(WorkspaceReadOnlyError, match="record of this conversation"):
            await backend.write_bytes(f"~/session/{history}/transcript.md", b"x")
    with pytest.raises(WorkspaceReadOnlyError, match="git's own state"):
        await backend.write_bytes(f"{API.path}/.g\u200cit/config", b"x")
    assert list(scratch.iterdir()) == []


@pytest.mark.parametrize("folder", ["", "x/"])
async def test_parts_of_a_bare_repository_made_at_once_never_make_one(
    tmp_path: Path, folder: str
) -> None:
    root = tmp_path / "api"
    root.mkdir()
    # Two backends, as a thread and a sub-agent sharing its files have.
    one, two = (HomeBackend([Mount(API, root, writable=True)], key=k) for k in "ab")
    for attempt in range(25):
        at = f"{API.path}/{attempt}/{folder}" if folder else f"{API.path}/"
        done = await asyncio.gather(
            one.write_bytes(f"{at}HEAD", b"ref: refs/heads/main\n"),
            two.make_dir(f"{at}objects"),
            one.make_dir(f"{at}refs"),
            return_exceptions=True,
        )
        made = root / f"{attempt}/{folder}" if folder else root
        assert not is_bare_repo(made)
        assert any(isinstance(each, WorkspaceReadOnlyError) for each in done)


async def test_a_path_naming_no_group_lands_in_the_default_place(tmp_path: Path) -> None:
    scratch, api = tmp_path / "scratch", tmp_path / "api"
    scratch.mkdir()
    api.mkdir()
    mounts = [Mount(SESSION, scratch, writable=True), Mount(API, api, writable=True)]
    await HomeBackend(mounts, key="t").write_bytes("notes.md", b"n")
    assert (scratch / "notes.md").read_bytes() == b"n"
    in_project = HomeBackend(mounts, key="t", default=API)
    await in_project.write_bytes("src/a.py", b"a")
    assert (api / "src" / "a.py").read_bytes() == b"a"
    assert await in_project.read_bytes("session/notes.md") == b"n"
    assert (await in_project.stat("src/a.py")).path == f"{HOME}/projects/api/src/a.py"


async def test_a_place_the_thread_has_no_mount_for_is_not_there(tmp_path: Path) -> None:
    backend, _scratch, _api, _web = _home(tmp_path)
    with pytest.raises(FileNotFoundError):
        _ = await backend.read_bytes("~/shared/recipes/chili.md")
    with pytest.raises(ValueError, match="outside your home"):
        _ = await backend.read_bytes("/etc/passwd")
