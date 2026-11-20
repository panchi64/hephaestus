"""The machines' write log: what a process in a machine wrote, by host path and window, and
every way the log can stop vouching for one."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import pytest

from services.vm.guest_writes import GuestWrites, host_path
from services.vm.spec import Bind

from .vm_support import FakeGuest, watched

SESSION = "/home/agent/session"


def _binds(root: Path) -> tuple[Bind, ...]:
    return (
        Bind(str(root / "session"), SESSION, False),
        Bind(str(root / "nested"), f"{SESSION}/inner", False),
        Bind(str(root / "ro"), "/home/agent/projects/ro", True),
    )


def _wrote(
    writes: GuestWrites,
    host: Path,
    since: int,
    until: int,
    *,
    inode: int = 0,
    replaced: bool = False,
) -> bool | None:
    return writes.wrote(host, since, until, inode=inode, replaced=replaced)


def test_a_guest_path_maps_through_the_innermost_writable_bind(tmp_path: Path):
    hosts = [
        (f"{SESSION}/inner", tmp_path / "nested"),
        (SESSION, tmp_path / "session"),
    ]
    assert host_path(hosts, f"{SESSION}/a.txt") == tmp_path / "session" / "a.txt"
    assert host_path(hosts, f"{SESSION}/inner/b") == tmp_path / "nested" / "b"
    assert host_path(hosts, "/home/agent/projects/ro/c") is None


async def test_a_reported_write_is_in_its_window_and_not_before_it(tmp_path: Path):
    writes = GuestWrites()
    guest = await watched(writes, "k", _binds(tmp_path))
    target = tmp_path / "session" / "a.txt"
    start = await writes.settle()

    guest.wrote(f"{SESSION}/a.txt")
    end = await writes.settle()

    assert _wrote(writes, target, start, end) is True
    assert _wrote(writes, target, end, await writes.settle()) is False
    assert _wrote(writes, tmp_path / "session" / "other.txt", start, end) is False


async def test_a_write_through_another_name_counts_by_inode(tmp_path: Path):
    writes = GuestWrites()
    guest = await watched(writes, "k", _binds(tmp_path))
    start = await writes.settle()
    guest.wrote(f"{SESSION}/alias", inode=77)
    end = await writes.settle()
    assert _wrote(writes, tmp_path / "session" / "a.txt", start, end, inode=77) is True
    assert _wrote(writes, tmp_path / "session" / "a.txt", start, end, inode=78) is False


async def test_a_renamed_folder_covers_what_is_in_it(tmp_path: Path):
    writes = GuestWrites()
    guest = await watched(writes, "k", _binds(tmp_path))
    start = await writes.settle()
    guest.wrote(f"{SESSION}/moved")
    end = await writes.settle()
    assert _wrote(writes, tmp_path / "session" / "moved" / "deep" / "f", start, end) is True


async def test_a_name_pointed_elsewhere_is_unknown_only_while_a_machine_could_have(
    tmp_path: Path,
):
    writes = GuestWrites()
    _ = await watched(writes, "k", _binds(tmp_path))
    target = tmp_path / "session" / "a.txt"
    start = await writes.settle()
    end = await writes.settle()
    # A link, a symlink or a delete is never reported, from either side.
    assert _wrote(writes, target, start, end, replaced=True) is None
    assert _wrote(writes, target, start, end) is False

    await writes.ending("k")
    writes.ended("k", deleted=True)
    later = await writes.settle()
    assert _wrote(writes, target, later, await writes.settle(), replaced=True) is False


async def test_settling_waits_for_what_was_reported_before_it(tmp_path: Path):
    writes = GuestWrites()
    guest = await watched(writes, "k", _binds(tmp_path))
    start = writes.seq()
    for n in range(50):
        guest.wrote(f"{SESSION}/f{n}")
    end = await writes.settle()
    assert all(_wrote(writes, tmp_path / "session" / f"f{n}", start, end) for n in range(50))


async def test_a_report_split_across_pieces_of_output_is_read_whole(tmp_path: Path):
    writes = GuestWrites()
    guest = await watched(writes, "k", _binds(tmp_path))
    start = await writes.settle()
    line = json.dumps({"w": f"{SESSION}/{'long-name-' * 20}", "ino": 5}) + "\n"
    guest.emit(line[:40])
    guest.emit(line[40:] + json.dumps({"w": f"{SESSION}/b", "ino": 6}) + "\n")
    end = await writes.settle()
    assert _wrote(writes, tmp_path / "session" / ("long-name-" * 20), start, end) is True
    assert _wrote(writes, tmp_path / "session" / "b", start, end) is True


async def test_an_unreadable_report_leaves_the_machine_unknown(tmp_path: Path):
    writes = GuestWrites()
    guest = await watched(writes, "k", _binds(tmp_path))
    start = await writes.settle()
    guest.emit("{not json\n")
    end = await writes.settle()
    assert _wrote(writes, tmp_path / "session" / "a.txt", start, end) is None


async def test_a_failed_barrier_makes_only_that_machines_paths_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("services.vm.guest_writes._BARRIER_S", 0.05)
    writes = GuestWrites()
    guest = await watched(writes, "k", _binds(tmp_path))
    other = tmp_path / "elsewhere"
    _ = await watched(writes, "j", (Bind(str(other), SESSION, False),))
    start = await writes.settle()

    guest.barrier_ok = False
    end = await writes.settle()

    assert _wrote(writes, tmp_path / "session" / "a.txt", start, end) is None
    assert _wrote(writes, other / "a.txt", start, end) is False
    # The next good barrier vouches again from there on.
    guest.barrier_ok = True
    again = await writes.settle()
    assert _wrote(writes, tmp_path / "session" / "a.txt", again, await writes.settle()) is False


async def test_a_watch_that_lost_track_stays_unknown_until_its_machine_is_deleted(
    tmp_path: Path,
):
    writes = GuestWrites()
    guest = await watched(writes, "k", _binds(tmp_path))
    start = await writes.settle()
    guest.lose_track()
    await asyncio.sleep(0)
    later = await writes.settle()
    target = tmp_path / "session" / "a.txt"

    assert _wrote(writes, target, start, later) is None
    assert _wrote(writes, target, later, await writes.settle()) is None

    await writes.ending("k")
    assert guest.killed, "the agent's processes are stopped before the last report"
    assert _wrote(writes, target, later, await writes.settle()) is None
    writes.ended("k", deleted=True)
    after = await writes.settle()
    assert _wrote(writes, target, after, await writes.settle()) is False


async def test_processes_that_will_not_die_leave_the_end_unknown_until_the_delete(
    tmp_path: Path,
):
    writes = GuestWrites()
    guest = await watched(writes, "k", _binds(tmp_path))
    guest.kill_ok = False
    target = tmp_path / "session" / "a.txt"
    start = await writes.settle()
    await writes.ending("k")
    assert _wrote(writes, target, start, await writes.settle()) is None
    writes.ended("k", deleted=True)
    after = await writes.settle()
    assert _wrote(writes, target, after, await writes.settle()) is False


async def test_a_machine_that_outlived_its_delete_stays_unknown_after_its_next_one(
    tmp_path: Path,
):
    writes = GuestWrites()
    _ = await watched(writes, "k", _binds(tmp_path))
    await writes.ending("k")
    writes.ended("k", deleted=False)
    target = tmp_path / "session" / "a.txt"
    start = await writes.settle()
    assert _wrote(writes, target, start, await writes.settle()) is None

    # The key's next machine ends cleanly; the one that escaped may still be writing.
    _ = await watched(writes, "k", _binds(tmp_path))
    await writes.ending("k")
    writes.ended("k", deleted=True)
    after = await writes.settle()
    assert _wrote(writes, target, after, await writes.settle()) is None


async def test_a_settle_racing_a_machines_end_leaves_no_lasting_gap(tmp_path: Path):
    writes = GuestWrites()
    guest = await watched(writes, "k", _binds(tmp_path))
    holding, released = asyncio.Event(), asyncio.Event()

    async def hold() -> None:
        guest.before_barrier.clear()
        holding.set()
        _ = await released.wait()

    guest.before_barrier.append(hold)
    settling = asyncio.create_task(writes.settle())
    _ = await holding.wait()
    await writes.ending("k")
    released.set()
    _ = await settling
    writes.ended("k", deleted=True)

    after = await writes.settle()
    assert _wrote(writes, tmp_path / "session" / "a.txt", after, await writes.settle()) is False


async def test_with_no_machine_nothing_was_written_by_one(tmp_path: Path):
    writes = GuestWrites()
    start = await writes.settle()
    assert _wrote(writes, tmp_path / "a.txt", start, await writes.settle()) is False


async def test_a_watch_that_never_starts_leaves_the_machine_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("services.vm.guest_writes._READY_S", 0.05)
    writes = GuestWrites()
    _ = await watched(writes, "k", _binds(tmp_path), FakeGuest(starts=False))
    start = writes.seq()
    assert _wrote(writes, tmp_path / "session" / "a.txt", start, await writes.settle()) is None


async def test_a_watch_that_exits_at_once_does_not_hold_up_the_machine(tmp_path: Path):
    writes = GuestWrites()
    _ = await asyncio.wait_for(
        watched(writes, "k", _binds(tmp_path), FakeGuest(ends=True)), timeout=1.0
    )
    start = writes.seq()
    assert _wrote(writes, tmp_path / "session" / "a.txt", start, await writes.settle()) is None


async def test_a_window_older_than_what_the_log_keeps_is_unknown(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("services.vm.guest_writes._KEPT", 3)
    writes = GuestWrites()
    guest = await watched(writes, "k", _binds(tmp_path))
    start = await writes.settle()
    for n in range(5):
        guest.wrote(f"{SESSION}/f{n}", inode=100 + n)
    end = await writes.settle()
    assert _wrote(writes, tmp_path / "session" / "f4", start, end) is True
    assert _wrote(writes, tmp_path / "session" / "untouched", start, end) is None
    assert _wrote(writes, tmp_path / "session" / "untouched", end, await writes.settle()) is False


async def test_a_host_call_makes_changes_in_its_folders_while_it_runs_unknown(tmp_path: Path):
    # Another agent's file tool, say a sub-agent's in the worktree its parent reads.
    writes = GuestWrites()
    worktree, elsewhere = tmp_path / "worktree", tmp_path / "elsewhere"
    start = await writes.settle()
    async with writes.host_call([worktree]):
        during = await writes.settle()
    end = await writes.settle()

    assert _wrote(writes, worktree / "a.py", start, end) is None
    assert _wrote(writes, worktree / "a.py", start, during) is None
    assert _wrote(writes, elsewhere / "a.py", start, end) is False
    assert _wrote(writes, worktree / "a.py", end, await writes.settle()) is False


async def test_settling_some_paths_asks_only_the_machines_that_mount_them(tmp_path: Path):
    writes = GuestWrites()
    _ = await watched(writes, "a", (Bind(str(tmp_path / "a"), "/w", False),))
    wedged = await watched(writes, "b", (Bind(str(tmp_path / "b"), "/w", False),))
    wedged.barrier_ok = False

    start = await writes.settle([tmp_path / "a" / "x"])
    end = await writes.settle([tmp_path / "a" / "x"])
    # The wedged machine was never asked, so nothing marks its folder unknown.
    assert _wrote(writes, tmp_path / "b" / "y", start, end) is False
    assert _wrote(writes, tmp_path / "b" / "y", end, await writes.settle()) is None
