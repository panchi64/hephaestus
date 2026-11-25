"""Reports which files processes in this machine write, so the host can tell them apart from
the operator's own edits to the same shared folders.

The folders are virtio-fs shares. fanotify in the guest reports a write (a cut by path
included) only when a guest process makes it, never the host's, and names the file through
the event's descriptor; each share's whole filesystem is marked, so a copy of its mount in
another namespace is covered too. inotify sees host changes too (as synthetic creates and
deletes), so it is used only for renames, whose paired move events only a guest rename
produces. Nothing that points a name elsewhere without writing (a link, a symlink, a new
folder, a delete) is reported; the host treats a re-pointed name as unknown while the
machine runs.

Runs as root, started by the platform for the machine's life; the agent's user can neither
stop it nor write where it takes its barriers. Prints one JSON object per line:

- ``{"ready": true}`` once every mount is watched;
- ``{"w": path, "ino": n}`` for a file a guest process wrote, or a rename's destination,
  with its inode (the host's own number for it), so a write through a hard link counts;
- ``{"barrier": n, "open": [{"w": path, "ino": n}, ...]}`` once everything before barrier
  file ``b-<n>`` is reported, with the watched files a guest process still holds open for
  writing;
- ``{"lost": reason}`` when events may have been missed from then on.

Standard library only; ``build_image.sh`` installs it at ``/opt/hephaestus/write_watch.py``.
"""

from __future__ import annotations

import ctypes
import json
import os
import select
import struct
import sys
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from typing import cast

#: Where the platform drops barrier files; only root can write here.
BARRIER_DIR = "/run/hephaestus/watch"
_BARRIER_PREFIX = "b-"

_FAN_CLASS_NOTIF = 0x0
_FAN_NONBLOCK = 0x2
_FAN_MARK_ADD = 0x1
#: The whole filesystem, not the mount: a process can copy a mount into a namespace of its
#: own (``unshare -Urm``), and a mount mark doesn't follow the copy.
_FAN_MARK_FILESYSTEM = 0x100
_FAN_MODIFY = 0x2
_FAN_CLOSE_WRITE = 0x8
_FAN_Q_OVERFLOW = 0x4000
_AT_FDCWD = -100
_FAN_META = struct.Struct("IBBHQii")

_IN_NONBLOCK = 0o4000
_IN_CLOSE_WRITE = 0x8
_IN_MOVED_TO = 0x80
_IN_CREATE = 0x100
_IN_DELETE_SELF = 0x400
_IN_Q_OVERFLOW = 0x4000
_IN_ISDIR = 0x40000000
_IN_META = struct.Struct("iIII")
_DIR_MASK = _IN_MOVED_TO | _IN_CREATE | _IN_DELETE_SELF
_BARRIER_MASK = _IN_CLOSE_WRITE

#: Folders whose contents a guest process cannot change through these mounts.
_SKIPPED = frozenset({".git"})


def fan_events(buf: bytes) -> Iterator[tuple[int, int]]:
    """Each event's mask and descriptor, from a buffer ``read`` from a fanotify group."""
    offset = 0
    while offset + _FAN_META.size <= len(buf):
        event_len, _vers, _res, _meta, mask, fd, _pid = cast(
            tuple[int, int, int, int, int, int, int], _FAN_META.unpack_from(buf, offset)
        )
        yield mask, fd
        offset += max(event_len, _FAN_META.size)


def in_events(buf: bytes) -> Iterator[tuple[int, int, str]]:
    """Each event's watch, mask and name, from a buffer ``read`` from an inotify instance."""
    offset = 0
    while offset + _IN_META.size <= len(buf):
        wd, mask, _cookie, length = cast(
            tuple[int, int, int, int], _IN_META.unpack_from(buf, offset)
        )
        start = offset + _IN_META.size
        name = buf[start : start + length].split(b"\0", 1)[0].decode(errors="surrogateescape")
        yield wd, mask, name
        offset = start + length


def writable_fd(flags: int) -> bool:
    """Whether ``flags`` (``/proc/<pid>/fdinfo``'s, octal) open a file for writing."""
    return flags & os.O_ACCMODE in (os.O_WRONLY, os.O_RDWR)


def shared_writable_map(perms: str) -> bool:
    """Whether a ``/proc/<pid>/maps`` permission field is a shared writable mapping, which
    writes the file without a write call."""
    return len(perms) >= 4 and perms[1] == "w" and perms[3] == "s"


def within(path: str, roots: Iterable[str]) -> bool:
    return any(path == root or path.startswith(root.rstrip("/") + "/") for root in roots)


def held_open(
    proc: Path, roots: list[str], me: int, devices: frozenset[int]
) -> list[tuple[str, int]]:
    """The files under ``roots`` (or on ``devices``, through a mount made elsewhere) some
    process other than ``me`` holds open for writing or maps shared and writable, each
    with its inode."""
    found: set[tuple[str, int]] = set()
    for entry in proc.iterdir():
        if not entry.name.isdigit() or int(entry.name) == me:
            continue
        found.update(_open_for_write(entry, roots, devices))
        found.update((path, _inode(path)) for path in _mapped_for_write(entry, roots))
    return sorted(found)


def _inode(path: str) -> int:
    """``path``'s inode, which the host shares, or 0 when it is gone."""
    try:
        return os.stat(path, follow_symlinks=False).st_ino
    except OSError:
        return 0


def _open_for_write(
    pid: Path, roots: list[str], devices: frozenset[int]
) -> Iterator[tuple[str, int]]:
    try:
        fds = list((pid / "fd").iterdir())
    except OSError:
        return
    for fd in fds:
        try:
            target = os.readlink(fd)
            info = (pid / "fdinfo" / fd.name).read_text(errors="surrogateescape")
        except OSError:
            continue
        try:
            # The descriptor itself, which reaches the file from any mount namespace.
            held = os.stat(fd)
            device, inode = held.st_dev, held.st_ino
        except OSError:
            device, inode = None, 0
        if not within(target, roots) and device not in devices:
            continue
        flags = next((ln.split()[1] for ln in info.splitlines() if ln.startswith("flags:")), "0")
        if writable_fd(int(flags, 8)):
            yield target, inode


def _mapped_for_write(pid: Path, roots: list[str]) -> Iterator[str]:
    try:
        # A mapped file's name is bytes; one that isn't UTF-8 must not stop the watch.
        maps = (pid / "maps").read_text(errors="surrogateescape")
    except OSError:
        return
    for line in maps.splitlines():
        fields = line.split(maxsplit=5)
        if len(fields) == 6 and shared_writable_map(fields[1]) and within(fields[5], roots):
            yield fields[5]


class _Libc:
    """The four calls this needs, typed."""

    def __init__(self) -> None:
        libc = ctypes.CDLL(None, use_errno=True)
        self._fan_init: Callable[..., object] = cast(Callable[..., object], libc.fanotify_init)
        self._fan_mark: Callable[..., object] = cast(Callable[..., object], libc.fanotify_mark)
        self._in_init: Callable[..., object] = cast(Callable[..., object], libc.inotify_init1)
        self._in_add: Callable[..., object] = cast(Callable[..., object], libc.inotify_add_watch)

    @staticmethod
    def _checked(result: object) -> int:
        value = int(cast(int, result))
        if value < 0:
            error = ctypes.get_errno()
            raise OSError(error, os.strerror(error))
        return value

    def fanotify_init(self) -> int:
        return self._checked(self._fan_init(_FAN_CLASS_NOTIF | _FAN_NONBLOCK, os.O_RDONLY))

    def fanotify_mark(self, fd: int, path: str) -> None:
        mask = ctypes.c_uint64(_FAN_MODIFY | _FAN_CLOSE_WRITE)
        flags = _FAN_MARK_ADD | _FAN_MARK_FILESYSTEM
        _ = self._checked(self._fan_mark(fd, flags, mask, _AT_FDCWD, path.encode()))

    def inotify_init(self) -> int:
        return self._checked(self._in_init(_IN_NONBLOCK))

    def inotify_add(self, fd: int, path: str, mask: int) -> int:
        return self._checked(self._in_add(fd, path.encode(), mask))


class Watcher:
    """The machine's watch over ``roots``, writing its lines to ``out``."""

    def __init__(self, roots: list[str], out: Callable[[str], None]) -> None:
        self._roots: list[str] = roots
        self._out: Callable[[str], None] = out
        self._libc: _Libc = _Libc()
        self._fan: int = self._libc.fanotify_init()
        self._ino: int = self._libc.inotify_init()
        self._dirs: dict[int, str] = {}
        self._barrier_wd: int = -1
        self._lost: bool = False
        #: The watched filesystems, by device.
        self._devices: frozenset[int] = frozenset(os.stat(root).st_dev for root in roots)

    def start(self) -> None:
        os.makedirs(BARRIER_DIR, mode=0o700, exist_ok=True)
        os.chmod(BARRIER_DIR, 0o700)
        self._barrier_wd = self._libc.inotify_add(self._ino, BARRIER_DIR, _BARRIER_MASK)
        for root in self._roots:
            self._libc.fanotify_mark(self._fan, root)
            self._watch_tree(root)
        self._emit({"ready": True})

    def run(self) -> None:
        while True:
            readable, _, _ = select.select([self._fan, self._ino], [], [])
            if self._fan in readable:
                self._drain_fan()
            if self._ino in readable:
                self._drain_ino()

    def _emit(self, line: dict[str, object]) -> None:
        self._out(json.dumps(line))

    def _lose(self, reason: str) -> None:
        if not self._lost:
            self._lost = True
            self._emit({"lost": reason})

    def _watch_tree(self, top: str) -> None:
        for here, dirs, _files in os.walk(top):
            dirs[:] = [d for d in dirs if d not in _SKIPPED]
            try:
                wd = self._libc.inotify_add(self._ino, here, _DIR_MASK)
            except OSError:
                self._lose(f"a folder could not be watched: {here}")
                continue
            self._dirs[wd] = here

    def _drain_fan(self) -> None:
        while True:
            try:
                buf = os.read(self._fan, 65536)
            except BlockingIOError:
                return
            for mask, fd in fan_events(buf):
                if mask & _FAN_Q_OVERFLOW:
                    self._lose("the write queue overflowed")
                if fd < 0:
                    continue
                try:
                    path = os.readlink(f"/proc/self/fd/{fd}")
                    # The host sees the same inode, so a write through another name for
                    # the file (a hard link) still names the file.
                    inode = os.fstat(fd).st_ino
                except OSError:
                    path, inode = "", 0
                finally:
                    os.close(fd)
                # Every write on a watched filesystem: one through a mount made elsewhere
                # names a path outside the roots, and the host matches it by inode.
                if path or inode:
                    self._emit({"w": path, "ino": inode})

    def _drain_ino(self) -> None:
        while True:
            try:
                buf = os.read(self._ino, 65536)
            except BlockingIOError:
                return
            for wd, mask, name in in_events(buf):
                if mask & _IN_Q_OVERFLOW:
                    self._lose("the rename queue overflowed")
                    continue
                if wd == self._barrier_wd:
                    if name.startswith(_BARRIER_PREFIX):
                        self._barrier(name)
                    continue
                here = self._dirs.get(wd)
                if here is None or not name:
                    continue
                path = os.path.join(here, name)
                if mask & _IN_ISDIR and mask & (_IN_CREATE | _IN_MOVED_TO):
                    self._watch_tree(path)
                if mask & _IN_MOVED_TO:
                    self._emit({"w": path, "ino": _inode(path)})

    def _barrier(self, name: str) -> None:
        # Everything queued before the barrier file was written is reported first.
        self._drain_fan()
        try:
            number = int(name.removeprefix(_BARRIER_PREFIX))
        except ValueError:
            return
        open_now = [
            {"w": path, "ino": inode}
            for path, inode in held_open(Path("/proc"), self._roots, os.getpid(), self._devices)
        ]
        self._emit({"barrier": number, "open": open_now})
        try:
            os.unlink(os.path.join(BARRIER_DIR, name))
        except OSError:
            pass


def main(roots: list[str]) -> None:
    def out(line: str) -> None:
        print(line, flush=True)

    watcher = Watcher(roots, out)
    watcher.start()
    watcher.run()


if __name__ == "__main__":
    main(sys.argv[1:])
