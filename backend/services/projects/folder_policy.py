"""Which folders of the operator's machine may be added to a thread.

The agent runs commands in an added folder, so the refusals cover what those commands could
turn against the operator: the system itself, and the folders holding keys and sign-ins.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from pathlib import Path

from core.exceptions import InvalidInputError

_SYSTEM = tuple(
    Path(p)
    for p in (
        "/bin",
        "/boot",
        "/dev",
        "/etc",
        "/lib",
        "/lib32",
        "/lib64",
        "/proc",
        "/root",
        "/run",
        "/sbin",
        "/sys",
        "/usr",
        "/var",
        "/Applications",
        "/Library",
        "/System",
        "/private/etc",
        "/private/var",
    )
)
#: The operator's own folders inside the system's: removable drives, and temporary files.
_WITHIN_SYSTEM = tuple(Path(p) for p in ("/run/media", "/var/tmp", "/private/var/folders"))

#: The hidden folders of the home that may be added, or whose folders may. Any other is
#: refused: applications keep keys and sign-ins there under names no list can keep up with.
_OPEN_HIDDEN = frozenset({".config", ".dotfiles", ".emacs.d", ".local", ".vim"})
#: Folders elsewhere in the home holding keys, sign-ins, or what the desktop runs at login.
_GUARDED = (
    ".config/1Password",
    ".config/Bitwarden",
    ".config/BraveSoftware",
    ".config/Signal",
    ".config/Slack",
    ".config/autostart",
    ".config/autostart-scripts",
    ".config/chromium",
    ".config/discord",
    ".config/environment.d",
    ".config/gcloud",
    ".config/gh",
    ".config/git",
    ".config/google-chrome",
    ".config/google-chrome-beta",
    ".config/kwalletrc",
    ".config/microsoft-edge",
    ".config/op",
    ".config/opera",
    ".config/plasma-workspace",
    ".config/rclone",
    ".config/sops",
    ".config/systemd",
    ".config/vivaldi",
    ".local/bin",
    ".local/share/applications",
    ".local/share/keyrings",
    ".local/share/kwalletd",
    ".local/share/systemd",
    "Library/Application Support",
    "Library/Containers",
    "Library/Cookies",
    "Library/Group Containers",
    "Library/Keychains",
    "Library/LaunchAgents",
    "snap",
)


def nests(inner: Path, outer: Path) -> bool:
    """Whether ``inner`` is ``outer`` or inside it, ignoring case: the operator's disk may be
    case-insensitive, so a differently cased spelling is the same folder."""
    parts, prefix = [p.casefold() for p in inner.parts], [p.casefold() for p in outer.parts]
    return parts[: len(prefix)] == prefix


def _inside(folder: Path, places: Iterable[Path]) -> bool:
    return any(nests(folder, place) for place in places)


def _closed_hidden(folder: Path, home: Path) -> bool:
    """Whether ``folder`` is in a hidden folder of ``home`` that isn't open to threads."""
    if not nests(folder, home):
        return False
    top = folder.parts[len(home.parts)].casefold()
    return top.startswith(".") and top not in _OPEN_HIDDEN


def ensure_addable(folder: Path, *, home: Path | None = None) -> None:
    """Refuse a folder no thread may be given.

    Args:
        folder: The folder, absolute and with its links resolved.
        home: The operator's home folder; this process's by default.

    Raises:
        InvalidInputError: The folder is refused, with a reason for the operator.
    """
    own = (home or Path.home()).resolve()
    if nests(own, folder):
        raise InvalidInputError(
            f"{folder} holds your whole home folder. Choose a folder inside it."
        )
    if any(nests(system, folder) for system in _SYSTEM) or (
        _inside(folder, _SYSTEM) and not _inside(folder, (*_WITHIN_SYSTEM, own))
    ):
        raise InvalidInputError(f"{folder} belongs to the system, so it can't be added.")
    guarded = [own / name for name in _GUARDED]
    if (
        _closed_hidden(folder, own)
        or _inside(folder, guarded)
        or any(nests(g, folder) for g in guarded)
    ):
        raise InvalidInputError(f"{folder} holds keys or sign-ins, so it can't be added.")


def covered(folder: Path, writable: bool, held: Sequence[tuple[Path, bool]]) -> bool:
    """Whether a thread that has ``held``, as (folder, writable) pairs, already reaches
    ``folder`` with this access.

    Raises:
        InvalidInputError: The folder overlaps one the thread has in any other way.
    """
    for root, root_writable in held:
        if nests(folder, root) and root_writable == writable:
            return True
        if nests(folder, root) or nests(root, folder):
            raise InvalidInputError(
                f"This thread already has {root}, which overlaps {folder}. Remove it first."
            )
    return False
