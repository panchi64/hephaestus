"""File operations under a folder the VM can write, following no link.

Each folder on the way is opened from the one before with ``O_NOFOLLOW``, and the last
name is acted on through that folder's fd. A process in the VM can swap any folder for a
link to a host path at any moment, so a check of the resolved path followed by a use of
the unresolved one would hand it the host; an fd chain leaves nothing to swap.

``rel`` is a POSIX path relative to ``root``; ``""`` is ``root`` itself. ``root`` is the
host's own folder and is opened as named.
"""

from __future__ import annotations

import errno
import os
import shutil
import stat
import uuid
from collections.abc import Generator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import BinaryIO

_DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
_MAX_COPY_DEPTH = 128
#: What a folder is renamed to while it is moved out. One left by a crash mid-copy may be
#: the only complete copy.
PARKED_PREFIX = ".hephaestus-moving-"


class LinkRefused(PermissionError):
    """A link sits where a folder or file was expected."""


@dataclass(frozen=True, slots=True)
class Entry:
    name: str
    is_dir: bool
    #: None for a folder, a link or anything else that isn't a regular file.
    size: int | None


def parts_of(rel: str) -> tuple[str, ...] | None:
    """``rel``'s names, or None when one is empty, ``.``, ``..`` or absolute."""
    if not rel:
        return ()
    parts = PurePosixPath(rel).parts
    if any(part in ("", ".", "..", "/") or "\0" in part for part in parts):
        return None
    return parts


def _checked(rel: str) -> tuple[str, ...]:
    parts = parts_of(rel)
    if parts is None:
        raise PermissionError(f"{rel!r} leaves its folder")
    return parts


def _open_dir(name: str, folder: int) -> int:
    try:
        return os.open(name, _DIR_FLAGS, dir_fd=folder)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR) and _is_link(name, folder):
            raise LinkRefused(f"{name!r} is a link, which is not followed") from exc
        raise


def _is_link(name: str, folder: int) -> bool:
    try:
        return stat.S_ISLNK(os.stat(name, dir_fd=folder, follow_symlinks=False).st_mode)
    except OSError:
        return False


@contextmanager
def folder_within(root: Path, parts: Sequence[str], *, create: bool = False) -> Generator[int]:
    """The fd of the folder at ``parts`` under ``root``. ``create`` makes missing ones.

    Raises ``LinkRefused`` for a link on the way, and ``OSError`` for one missing.
    """
    opened: list[int] = []
    try:
        fd = os.open(root, os.O_RDONLY | os.O_DIRECTORY)
        opened.append(fd)
        for part in parts:
            if create:
                try:
                    os.mkdir(part, dir_fd=fd)
                except FileExistsError:
                    pass
            fd = _open_dir(part, fd)
            opened.append(fd)
        yield fd
    finally:
        for fd in opened:
            os.close(fd)


@contextmanager
def _leaf(root: Path, rel: str, *, create_parents: bool = False) -> Generator[tuple[int, str]]:
    """The fd of ``rel``'s folder and its last name; refuses ``root`` itself."""
    parts = _checked(rel)
    if not parts:
        raise IsADirectoryError(rel)
    with folder_within(root, parts[:-1], create=create_parents) as folder:
        yield folder, parts[-1]


def _open_file(folder: int, name: str, flags: int) -> int:
    """``name`` opened with ``flags``, refusing a link and anything not a regular file."""
    try:
        # Non-blocking, so a FIFO planted in place of the file can't hold the open.
        fd = os.open(name, flags | os.O_NOFOLLOW | os.O_NONBLOCK, 0o666, dir_fd=folder)
    except OSError as exc:
        if exc.errno == errno.ELOOP or _is_link(name, folder):
            raise LinkRefused(f"{name!r} is a link, which is not followed") from exc
        raise
    mode = os.fstat(fd).st_mode
    if stat.S_ISREG(mode):
        return fd
    os.close(fd)
    if stat.S_ISDIR(mode):
        raise IsADirectoryError(name)
    raise OSError(errno.EINVAL, f"{name!r} is not a regular file")


def read_file(root: Path, rel: str, *, limit: int | None = None) -> tuple[bytes, os.stat_result]:
    """The bytes (at most ``limit``) and status of the regular file at ``rel``."""
    with _leaf(root, rel) as (folder, name):
        fd = _open_file(folder, name, os.O_RDONLY)
        with os.fdopen(fd, "rb") as file:
            return file.read(-1 if limit is None else limit), os.fstat(fd)


@contextmanager
def open_within(root: Path, rel: str) -> Generator[BinaryIO]:
    """The regular file at ``rel`` open for reading, for a copy too large to read whole."""
    with _leaf(root, rel) as (folder, name):
        fd = _open_file(folder, name, os.O_RDONLY)
    with os.fdopen(fd, "rb") as file:
        yield file


def read_within(
    root: Path, rel: str, *, limit: int | None = None
) -> tuple[bytes, os.stat_result] | None:
    """:func:`read_file`, or None when it can't be read."""
    try:
        return read_file(root, rel, limit=limit)
    except OSError:
        return None


def write_file(root: Path, rel: str, data: bytes, *, executable: bool | None = None) -> None:
    """Rewrites the file at ``rel`` in place (so an editor reloads it rather than losing
    it), creating it and its folders as needed. ``executable`` sets or clears its execute
    bits; None leaves them."""
    with _leaf(root, rel, create_parents=True) as (folder, name):
        fd = _open_file(folder, name, os.O_WRONLY | os.O_CREAT)
        with os.fdopen(fd, "wb") as file:
            _ = file.truncate(0)
            _ = file.write(data)
            if executable is not None:
                current = os.fstat(fd).st_mode & 0o7777
                exec_bits = stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH
                wanted = (current | (current & 0o444) >> 2) if executable else current & ~exec_bits
                if wanted != current:
                    os.fchmod(fd, wanted)


def copy_into(root: Path, rel: str, source: BinaryIO, mode: int) -> None:
    """A new file at ``rel`` holding ``source``'s bytes, in place of a file or link there,
    creating its folders as needed."""
    with _leaf(root, rel, create_parents=True) as (folder, name):
        with suppress(FileNotFoundError):
            info = os.stat(name, dir_fd=folder, follow_symlinks=False)
            if stat.S_ISDIR(info.st_mode):
                raise IsADirectoryError(rel)
            os.unlink(name, dir_fd=folder)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        fd = os.open(name, flags, stat.S_IMODE(mode), dir_fd=folder)
        with os.fdopen(fd, "wb") as file:
            shutil.copyfileobj(source, file)


def link_text(root: Path, rel: str) -> str:
    """What the link at ``rel`` points at, never followed."""
    with _leaf(root, rel) as (folder, name):
        return os.readlink(name, dir_fd=folder)


def make_link(root: Path, rel: str, points_at: str) -> None:
    """Puts a link at ``rel`` pointing at ``points_at``, in place of a file or link there."""
    with _leaf(root, rel, create_parents=True) as (folder, name):
        try:
            info = os.stat(name, dir_fd=folder, follow_symlinks=False)
        except FileNotFoundError:
            info = None
        if info is not None:
            if stat.S_ISDIR(info.st_mode):
                raise IsADirectoryError(rel)
            os.unlink(name, dir_fd=folder)
        os.symlink(points_at, name, dir_fd=folder)


def stat_within(root: Path, rel: str) -> os.stat_result:
    """The status of ``rel`` itself; a link reports as a link."""
    parts = _checked(rel)
    if not parts:
        return os.stat(root)
    with folder_within(root, parts[:-1]) as folder:
        return os.stat(parts[-1], dir_fd=folder, follow_symlinks=False)


def exists_within(root: Path, rel: str) -> bool:
    try:
        _ = stat_within(root, rel)
    except OSError:
        return False
    return True


def list_within(root: Path, rel: str) -> list[Entry]:
    """The folder's entries, sorted by name; a link is listed as a file of no size."""
    entries: list[Entry] = []
    # Each entry's status is read through the folder's fd, so it stays open until done.
    with folder_within(root, _checked(rel)) as fd, os.scandir(fd) as scan:
        for child in sorted(scan, key=lambda child: child.name):
            try:
                info = child.stat(follow_symlinks=False)
            except OSError:
                entries.append(Entry(child.name, is_dir=False, size=None))
                continue
            is_dir = stat.S_ISDIR(info.st_mode)
            size = info.st_size if stat.S_ISREG(info.st_mode) else None
            entries.append(Entry(child.name, is_dir=is_dir, size=size))
    return entries


def files_within(root: Path, rel: str) -> list[str]:
    """The names of the regular files directly in the folder at ``rel``, sorted; empty when
    something on the way is a link or it can't be read."""
    try:
        return [e.name for e in list_within(root, rel) if not e.is_dir and e.size is not None]
    except OSError:
        return []


def make_dirs(root: Path, rel: str) -> None:
    try:
        with folder_within(root, _checked(rel), create=True):
            pass
    except NotADirectoryError as exc:
        # A file at the folder's own name exists; one further up is in the way.
        try:
            leaf = stat_within(root, rel)
        except OSError:
            raise exc from None
        if stat.S_ISREG(leaf.st_mode):
            raise FileExistsError(errno.EEXIST, f"{rel!r} is a file") from exc
        raise


def remove_within(root: Path, rel: str) -> None:
    """Removes the file, link or folder (with what it holds) at ``rel``; a link is removed,
    never what it points at."""
    with _leaf(root, rel) as (folder, name):
        _remove_at(folder, name)


def move_out(root: Path, rel: str, target: Path, *, restore_on_failure: bool = True) -> None:
    """Moves what is at ``rel`` (a file, link or folder, never followed) to ``target``, a
    host path the VM can't reach.

    It is first renamed to a name of ours beside it, which is atomic and never follows the
    leaf; a copy across file systems then reads it by fds alone. A copy that fails puts
    it back under ``rel`` for another try, unless ``restore_on_failure`` is off: what is
    being moved out (a repository git would run) then stays under the parked name."""
    with _leaf(root, rel) as (folder, name):
        _ = os.stat(name, dir_fd=folder, follow_symlinks=False)
        parked = f"{PARKED_PREFIX}{uuid.uuid4().hex}"
        os.rename(name, parked, src_dir_fd=folder, dst_dir_fd=folder)
        target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.rename(parked, target, src_dir_fd=folder)
            return
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise
        dest = os.open(target.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            _copy(folder, parked, dest, target.name)
        except BaseException:
            with suppress(OSError):
                _remove_at(dest, target.name)
            if restore_on_failure:
                with suppress(OSError):
                    os.rename(parked, name, src_dir_fd=folder, dst_dir_fd=folder)
            raise
        finally:
            os.close(dest)
        _remove_at(folder, parked)


def move_in(source: Path, root: Path, rel: str) -> None:
    """Moves ``source``, a host path the VM can't reach, to ``rel``, which must be free."""
    with _leaf(root, rel, create_parents=True) as (folder, name):
        try:
            os.rename(source, name, dst_dir_fd=folder)
            return
        except OSError as exc:
            if exc.errno != errno.EXDEV:
                raise
        src = os.open(source.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            _copy(src, source.name, folder, name)
        except BaseException:
            with suppress(OSError):
                _remove_at(folder, name)
            raise
        finally:
            os.close(src)
    _remove_at_path(source)


def _copy(src_dir: int, src: str, dst_dir: int, dst: str, depth: int = 0) -> None:
    """Copies ``src`` to ``dst`` by fds: folders and regular files, links as links;
    anything else (a FIFO, a device) is left out. Each level holds two fds open, so the
    depth is capped."""
    if depth > _MAX_COPY_DEPTH:
        raise OSError(errno.ELOOP, f"{src!r} nests deeper than {_MAX_COPY_DEPTH} folders")
    info = os.stat(src, dir_fd=src_dir, follow_symlinks=False)
    if stat.S_ISLNK(info.st_mode):
        os.symlink(os.readlink(src, dir_fd=src_dir), dst, dir_fd=dst_dir)
    elif stat.S_ISREG(info.st_mode):
        fd = os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=src_dir)
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW
        out = os.open(dst, flags, 0o644, dir_fd=dst_dir)
        os.fchmod(out, stat.S_IMODE(info.st_mode))
        with os.fdopen(fd, "rb") as reader, os.fdopen(out, "wb") as writer:
            shutil.copyfileobj(reader, writer)
    elif stat.S_ISDIR(info.st_mode):
        os.mkdir(dst, 0o755, dir_fd=dst_dir)
        inner_src = _open_dir(src, src_dir)
        try:
            inner_dst = _open_dir(dst, dst_dir)
            try:
                for name in os.listdir(inner_src):
                    _copy(inner_src, name, inner_dst, name, depth + 1)
            finally:
                os.close(inner_dst)
        finally:
            os.close(inner_src)


def _remove_at(folder: int, name: str) -> None:
    info = os.stat(name, dir_fd=folder, follow_symlinks=False)
    if stat.S_ISDIR(info.st_mode):
        shutil.rmtree(name, dir_fd=folder)
    else:
        os.unlink(name, dir_fd=folder)


def _remove_at_path(path: Path) -> None:
    parent = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        _remove_at(parent, path.name)
    finally:
        os.close(parent)


def remove_empty_dirs(root: Path, rel: str) -> None:
    """Removes ``rel``'s folder and each above it that is left empty, up to ``root``."""
    parts = list(_checked(rel)[:-1])
    while parts:
        try:
            with folder_within(root, parts[:-1]) as folder:
                os.rmdir(parts[-1], dir_fd=folder)
        except OSError:
            return
        _ = parts.pop()
