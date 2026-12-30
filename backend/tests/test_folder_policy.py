"""Which folders may be added to a thread, and what counts as one it already has."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.exceptions import InvalidInputError
from services.projects.folder_policy import covered, ensure_addable

HOME = Path("/home/ada")


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/home",
        "/home/ada",
        "/etc",
        "/etc/ssh",
        "/usr/share",
        "/run",
        "/home/ada/.ssh",
        "/home/ada/.SSH/keys",
        "/home/ada/.config",
        "/home/ada/.config/gh",
        "/home/ada/.local",
        "/home/ada/.local/share/keyrings",
        "/home/ada/Library",
        "/home/ada/.var/app",
        "/home/ada/.mozilla/firefox",
        "/home/ada/.some-new-app",
        "/home/ada/snap/firefox",
        "/home/ada/.config/plasma-workspace/env",
        "/home/ada/.config/environment.d",
        "/home/ada/.config/fish",
        "/home/ada/.config/hypr",
        "/home/ada/.config/containers",
        "/home/ada/.local/share/gnome-shell",
        "/home/ada/.local/bin",
        "/home/ada/Library/Application Support/Firefox",
    ],
)
def test_system_home_and_key_folders_are_refused(path: str) -> None:
    with pytest.raises(InvalidInputError):
        ensure_addable(Path(path), home=HOME)


@pytest.mark.parametrize(
    "path",
    [
        "/home/ada/Pictures",
        "/home/ada/.config/nvim",
        "/home/ada/.dotfiles",
        "/home/ada/Pictures/.hidden",
        "/run/media/ada/CAMERA",
        "/mnt/photos",
        "/media/ada/disk",
        "/Volumes/Photos",
        "/home/ada-old",
    ],
)
def test_the_operators_own_folders_are_allowed(path: str) -> None:
    ensure_addable(Path(path), home=HOME)


def test_a_home_the_system_keeps_under_var_is_the_operators() -> None:
    ensure_addable(Path("/var/home/ada/Pictures"), home=Path("/var/home/ada"))


def test_a_folder_inside_one_already_held_is_covered() -> None:
    held = [(Path("/p/photos"), True)]
    assert covered(Path("/p/photos/2024"), True, held)
    assert not covered(Path("/p/photos-old"), True, held)


@pytest.mark.parametrize(
    ("path", "writable"), [("/p/photos/2024", False), ("/p", True), ("/p", False)]
)
def test_any_other_overlap_is_refused(path: str, writable: bool) -> None:
    with pytest.raises(InvalidInputError):
        _ = covered(Path(path), writable, [(Path("/p/photos"), True)])
