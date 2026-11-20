"""The guest write watch's parsing, read on the host: the kernel's event records, and which
processes hold a watched file open for writing. The watch itself runs only in a machine
(``tests/test_vm_guest_live.py``)."""

from __future__ import annotations

import os
import struct
from pathlib import Path

from vm.write_watch import (
    fan_events,
    held_open,
    in_events,
    shared_writable_map,
    within,
    writable_fd,
)


def test_fanotify_records_are_read_one_after_another():
    def record(mask: int, fd: int) -> bytes:
        return struct.pack("IBBHQii", 24, 3, 0, 24, mask, fd, 1234)

    assert list(fan_events(record(0x2, 7) + record(0x8, 9))) == [(0x2, 7), (0x8, 9)]


def test_inotify_records_carry_their_padded_names():
    def record(wd: int, mask: int, name: bytes) -> bytes:
        padded = name + b"\0" * (16 - len(name))
        return struct.pack("iIII", wd, mask, 0, len(padded)) + padded

    events = list(in_events(record(1, 0x80, b"CLAUDE.md") + record(2, 0x100, b"")))
    assert events == [(1, 0x80, "CLAUDE.md"), (2, 0x100, "")]


def test_only_write_access_counts_as_open_for_writing():
    assert writable_fd(os.O_WRONLY) and writable_fd(os.O_RDWR | os.O_APPEND)
    assert not writable_fd(os.O_RDONLY)


def test_only_a_shared_writable_mapping_writes_the_file():
    assert shared_writable_map("rw-s")
    assert not shared_writable_map("rw-p") and not shared_writable_map("r--s")


def test_a_root_covers_itself_and_below_but_not_a_sibling_sharing_its_prefix():
    roots = ["/home/agent/session"]
    assert within("/home/agent/session", roots) and within("/home/agent/session/a", roots)
    assert not within("/home/agent/session-old/a", roots)


def test_held_open_finds_writers_and_shared_maps_but_not_readers_or_itself(tmp_path: Path):
    proc = tmp_path / "proc"
    root = tmp_path / "share"
    root.mkdir()

    def process(pid: int, fds: dict[int, tuple[Path, int]], maps: str = "") -> None:
        base = proc / str(pid)
        (base / "fd").mkdir(parents=True)
        (base / "fdinfo").mkdir()
        for fd, (target, flags) in fds.items():
            (base / "fd" / str(fd)).symlink_to(target)
            _ = (base / "fdinfo" / str(fd)).write_text(f"pos:\t0\nflags:\t{flags:o}\n")
        _ = (base / "maps").write_text(maps)

    process(10, {3: (root / "written", os.O_WRONLY), 4: (root / "read", os.O_RDONLY)})
    process(11, {}, maps=f"7f00-7f10 rw-s 00000000 00:00 0 {root / 'mapped'}\n")
    process(12, {3: (root / "mine", os.O_RDWR)})
    process(13, {3: (tmp_path / "elsewhere", os.O_WRONLY)})
    (proc / "self").mkdir()

    found = held_open(proc, [str(root)], me=12, devices=frozenset())

    assert [path for path, _ in found] == [str(root / "mapped"), str(root / "written")]
