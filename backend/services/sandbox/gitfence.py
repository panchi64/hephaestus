"""The fence around every git the backend runs on the host.

A repository's config can name programs git runs (a filter, a textconv driver, an
included config naming more), and a guest with root can rewrite the operator's own
`.git/config` from inside the VM. So each host git runs under the OS sandbox: no network,
writes only to the repository it acts on and a scratch folder of its own, no signals to
anything outside the call, and no reads of user folders, other disks, temp folders or the
platform's data directory beyond that repository. Its global config is a copy holding only
the operator's identity, line-ending and LFS settings. Without a working sandbox it does
not run.

macOS uses `sandbox-exec` with a profile whose paths are parameters, so no path is ever
spliced into the profile text; Linux uses `bwrap`. Known limit on macOS: a process that
calls `setsid` outlives the call, still inside the profile.
"""

from __future__ import annotations

import asyncio
import atexit
import contextlib
import functools
import logging
import os
import shutil
import signal
import subprocess
import sys
import tempfile
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

logger = logging.getLogger(__name__)

#: Deprecated by Apple yet still shipped; running this git in the conversation's VM is
#: what would replace it.
_SANDBOX_EXEC = "/usr/bin/sandbox-exec"
#: How long a call's output may stay open after git exits, held by something it spawned.
_DRAIN_TIMEOUT_S = 5.0

#: What the operator installs to give the backend's git a fence on each platform.
INSTALL_HINT = (
    "the backend's git runs only inside the OS sandbox: on Linux install bubblewrap "
    + "(`bwrap`); on macOS `/usr/bin/sandbox-exec` must be present"
)


class GitFenceError(Exception):
    """No fence could be set up for a call, so git did not run."""


@dataclass(frozen=True, slots=True)
class Fence:
    """The sandbox found on this machine and what git itself needs to run inside it."""

    kind: Literal["seatbelt", "bwrap"]
    #: The sandbox's own program.
    tool: str
    #: The real git binary: on macOS `/usr/bin/git` is an `xcrun` shim that would run
    #: `xcodebuild` against an empty cache on every call.
    git: str
    #: Read under a denied folder all the same: git's exec path, git-lfs, the global
    #: ignore and attributes files, the sanitized global config.
    support: tuple[Path, ...]
    #: What git reads as its global config: the operator's identity, line-ending and
    #: LFS settings copied out of theirs, so credentials and included files stay out.
    global_config: Path | None


@dataclass(frozen=True, slots=True)
class Scope:
    """What one git call may touch. Every path is absolute and resolved."""

    cwd: Path
    writable: tuple[Path, ...]
    readable: tuple[Path, ...]
    #: Folders read-denied apart from the paths above: the operator's home, the data dir.
    denied: tuple[Path, ...]


def _real(path: Path) -> Path:
    return Path(os.path.realpath(path))


def _carried(key: str) -> bool:
    """Whether a global config key is copied into the fence's global config."""
    return key in _CARRIED_KEYS or (key.startswith("filter.lfs.") and key.count(".") == 2)


_CARRIED_KEYS = frozenset(
    {
        "user.name",
        "user.email",
        "core.autocrlf",
        "core.eol",
        "core.safecrlf",
        "core.excludesfile",
        "core.attributesfile",
        "init.defaultbranch",
    }
)
_PATH_KEYS = frozenset({"core.excludesfile", "core.attributesfile"})


def _sanitized_global(git: str) -> tuple[Path, list[Path]]:
    """A copy of the operator's global config, includes resolved, holding only the keys
    git needs to commit as them, and the files those keys name."""
    listed = subprocess.run(
        [git, "config", "--global", "--includes", "--list", "-z"],
        capture_output=True,
        text=True,
        timeout=10,
    ).stdout
    folder = Path(tempfile.mkdtemp(prefix="heph-git-config-"))
    _ = atexit.register(shutil.rmtree, folder, True)
    config = folder / "config"
    config.touch(mode=0o600)
    named: list[Path] = []
    for entry in listed.split("\0"):
        key, _, value = entry.partition("\n")
        if not _carried(key):
            continue
        _ = subprocess.run(
            [git, "config", "--file", str(config), "--add", key, value],
            capture_output=True,
            check=True,
            timeout=10,
        )
        if key in _PATH_KEYS:
            named.append(Path(os.path.expanduser(value)))
    return _real(config), named


def _git_support(git: str) -> tuple[str, tuple[Path, ...], Path]:
    """The real git binary, the paths git reads outside a repository (its exec path,
    git-lfs, the global ignore and attributes files) and the sanitized global config."""
    exec_path = subprocess.run(
        [git, "--exec-path"], capture_output=True, text=True, check=True, timeout=10
    ).stdout.strip()
    real_git = _real(Path(exec_path) / "git")
    support: list[Path] = [_real(Path(exec_path)), real_git, real_git.parent]
    lfs = shutil.which("git-lfs")
    if lfs is not None:
        support.append(_real(Path(lfs)))
    xdg = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "git"
    config, named = _sanitized_global(str(real_git))
    support += [xdg / "ignore", xdg / "attributes", config.parent, *named]
    absolute = [p for p in support if p.is_absolute()]
    paths = tuple(dict.fromkeys([*absolute, *(_real(p) for p in absolute)]))
    return str(real_git), paths, config


@functools.cache
def detect() -> Fence | str:
    """This machine's fence, or why there is none. Decided once per process."""
    found = _find()
    if isinstance(found, str):
        logger.error("host git is off: %s", found)
    return found


def _find() -> Fence | str:
    git = shutil.which("git")
    if git is None:
        return "git is not installed"
    if sys.platform == "darwin":
        tool = _SANDBOX_EXEC if os.access(_SANDBOX_EXEC, os.X_OK) else None
        kind: Literal["seatbelt", "bwrap"] = "seatbelt"
        probe = [_SANDBOX_EXEC, "-p", "(version 1)(allow default)", "/usr/bin/true"]
    elif sys.platform.startswith("linux"):
        tool = shutil.which("bwrap")
        kind = "bwrap"
        probe = [tool or "bwrap", "--unshare-all", "--ro-bind", "/", "/", "true"]
    else:
        return f"there is no git sandbox for {sys.platform}"
    if tool is None:
        return f"the sandbox program is missing; {INSTALL_HINT}"
    try:
        started = subprocess.run(probe, capture_output=True, text=True, timeout=10)
        real_git, support, config = _git_support(git)
    except (OSError, subprocess.SubprocessError) as exc:
        return f"the sandbox could not start ({exc}); {INSTALL_HINT}"
    if started.returncode != 0:
        why = started.stderr.strip() or f"exit {started.returncode}"
        return f"the sandbox could not start ({why}); {INSTALL_HINT}"
    return Fence(kind, tool, real_git, support, config)


def safe_path(path: Path) -> Path:
    """``path`` as the fence names it: absolute and resolved.

    Raises:
        GitFenceError: The path can't be named safely.
    """
    text = str(path)
    if "\0" in text or not path.is_absolute():
        raise GitFenceError(f"{text!r} cannot be named in the git sandbox")
    return _real(path)


@functools.cache
def _profile(writable: int, readable: int, denied: int) -> str:
    """The seatbelt profile for that many paths of each kind, named only as parameters."""
    w = " ".join(f'(subpath (param "W{i}"))' for i in range(writable))
    r = " ".join(f'(subpath (param "R{i}"))' for i in range(readable))
    d = " ".join(f'(subpath (param "D{i}"))' for i in range(denied))
    rules = [
        "(version 1)",
        "(allow default)",
        "(deny network*)",
        # A program the profile can't reach still could be started for it by launchd, an
        # AppleEvent or LaunchServices, outside the sandbox.
        "(deny lsopen)",
        "(deny appleevent-send)",
        "(deny mach-lookup)",
        '(allow mach-lookup (global-name "com.apple.system.opendirectoryd.libinfo")'
        + ' (global-name "com.apple.system.notification_center")'
        + ' (global-name "com.apple.logd") (global-name "com.apple.system.logger"))',
        "(deny signal)",
        "(allow signal (target same-sandbox))",
        "(deny file-write*)",
        f'(allow file-write* (literal "/dev/null") {w})',
        # Later rules win: the repository and git's own files stay readable below.
        f"(deny file-read-data {d})",
        f"(allow file-read-data {w} {r})",
    ]
    return "\n".join(rules)


#: Read-denied on macOS besides a call's own: every user's home, other disks, and the
#: temp and runtime folders other programs keep their files and sockets in.
_SEATBELT_DENIED = (
    Path("/Users"),
    Path("/Volumes"),
    Path("/private/var/folders"),
    Path("/private/tmp"),
    Path("/private/var/tmp"),
    Path("/private/var/run"),
)
#: Hidden on Linux besides a call's own: sockets for agents and daemons, temp folders,
#: homes and other disks.
_BWRAP_HIDDEN = ("/tmp", "/var/tmp", "/run", "/home", "/media", "/mnt")


def seatbelt_argv(fence: Fence, scope: Scope, argv: Sequence[str]) -> list[str]:
    readable = (*scope.readable, *fence.support)
    denied = (*_SEATBELT_DENIED, *scope.denied)
    params: list[str] = []
    for prefix, paths in (("W", scope.writable), ("R", readable), ("D", denied)):
        for i, path in enumerate(paths):
            params += ["-D", f"{prefix}{i}={safe_path(path)}"]
    profile = _profile(len(scope.writable), len(readable), len(denied))
    return [fence.tool, *params, "-p", profile, fence.git, *argv]


def bwrap_argv(fence: Fence, scope: Scope, argv: Sequence[str]) -> list[str]:
    """Read-only system, an empty home and data dir, then the allowed paths bound back."""
    args = [fence.tool, "--unshare-all", "--die-with-parent", "--new-session"]
    args += ["--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc"]
    hidden = [h for h in _BWRAP_HIDDEN if h in _BWRAP_HIDDEN[:3] or Path(h).is_dir()]
    for path in hidden:
        args += ["--tmpfs", path]
    denied = [
        safe_path(p)
        for p in scope.denied
        if p.is_dir() and not any(safe_path(p).is_relative_to(h) for h in hidden)
    ]
    outermost = [
        str(path)
        for path in denied
        if not any(path != other and path.is_relative_to(other) for other in denied)
    ]
    for path in outermost:
        args += ["--tmpfs", path]
    readable = [safe_path(p) for p in (*scope.readable, *fence.support)]
    writable = [safe_path(p) for p in scope.writable]
    for path in readable:
        args += ["--ro-bind-try", str(path), str(path)]
    for path in writable:
        args += ["--bind", str(path), str(path)]
    # A write to a hidden folder must fail, not vanish with the sandbox. After the binds,
    # whose mount points are made in these folders; one a bind covers is no longer hidden.
    for path in (*hidden, *outermost):
        if not any(safe_path(Path(path)).is_relative_to(p) for p in (*readable, *writable)):
            args += ["--remount-ro", path]
    args += ["--chdir", str(safe_path(scope.cwd)), "--", fence.git, *argv]
    return args


async def run_fenced(
    argv: Sequence[str], scope: Scope, env: Mapping[str, str]
) -> tuple[int, bytes, bytes]:
    """``git`` with ``argv`` inside the fence, in a scratch folder removed afterwards.

    Raises:
        GitFenceError: There is no fence, or it could not start.
    """
    fence = detect()
    if isinstance(fence, str):
        raise GitFenceError(fence)
    scratch = _real(Path(tempfile.mkdtemp(prefix="heph-git-")))
    try:
        scope = Scope(
            cwd=scope.cwd,
            writable=(*scope.writable, scratch),
            readable=scope.readable,
            denied=scope.denied,
        )
        build = seatbelt_argv if fence.kind == "seatbelt" else bwrap_argv
        command = build(fence, scope, argv)
        try:
            proc = await asyncio.create_subprocess_exec(
                *command,
                cwd=str(scope.cwd),
                env={**env, **_fence_env(fence, scratch)},
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except FileNotFoundError as exc:
            raise GitFenceError(f"the sandbox program is gone ({exc}); {INSTALL_HINT}") from exc
        return await _collect(proc)
    finally:
        shutil.rmtree(scratch, ignore_errors=True)


def _fence_env(fence: Fence, scratch: Path) -> dict[str, str]:
    env = {"TMPDIR": str(scratch)}
    if fence.global_config is not None:
        env["GIT_CONFIG_GLOBAL"] = str(fence.global_config)
    return env


async def _collect(proc: asyncio.subprocess.Process) -> tuple[int, bytes, bytes]:
    """The call's exit code and output; whatever it left running in its session is
    killed once git exits, so nothing it started outlives the call."""
    assert proc.stdout is not None and proc.stderr is not None
    out = asyncio.ensure_future(proc.stdout.read())
    err = asyncio.ensure_future(proc.stderr.read())
    code = await proc.wait()
    # The session is the one this call created, led by the process it started.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(proc.pid, signal.SIGKILL)
    _, pending = await asyncio.wait((out, err), timeout=_DRAIN_TIMEOUT_S)
    for task in pending:
        _ = task.cancel()
    return code, _read(out), _read(err)


def _read(task: asyncio.Future[bytes]) -> bytes:
    return task.result() if task.done() and not task.cancelled() else b""
