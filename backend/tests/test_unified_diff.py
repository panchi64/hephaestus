"""The diffs the app builds itself, checked against git's own reading of them."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from services.unified_diff import unified_diff


def _diff(before: str, after: str) -> str:
    return unified_diff(before, after, fromfile="a/n.txt", tofile="b/n.txt")


def test_a_last_line_without_a_newline_stays_off_the_next() -> None:
    assert _diff("one\ntwo", "one\ntwo\nthree").splitlines()[3:] == [
        " one",
        "-two",
        "\\ No newline at end of file",
        "+two",
        "+three",
        "\\ No newline at end of file",
    ]


def test_no_change_is_no_diff() -> None:
    assert _diff("one", "one") == ""


@pytest.mark.parametrize(
    ("before", "after"),
    [
        ("one\ntwo", "one\ntwo\n"),
        ("one\ntwo\n", "one\ntwo"),
        ("a\nb", "c\nd"),
        ("", "new\n"),
        ("old", ""),
        ("a\fb\nc\n", "a\fb\nd\n"),
        ("a\u2028b\nc\n" + "x\n" * 20 + "y\n", "a\u2028b\nC\n" + "x\n" * 20 + "Y\n"),
        ("a\r\nb\r\n", "a\r\nc\r\n"),
        ("\n\n", "\n"),
    ],
)
def test_git_applies_it_to_the_same_result(tmp_path: Path, before: str, after: str) -> None:
    target = tmp_path / "n.txt"
    _ = target.write_bytes(before.encode())
    _ = subprocess.run(
        ["git", "apply", "--whitespace=nowarn", "-"],
        input=_diff(before, after).encode(),
        cwd=tmp_path,
        check=True,
        capture_output=True,
    )
    assert target.read_bytes() == after.encode()
