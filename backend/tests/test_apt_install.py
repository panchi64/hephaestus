"""The guest's one root command refuses anything but package names, checked on the host
because the refusal happens before apt runs."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "vm" / "apt-install"


@pytest.mark.parametrize(
    "args",
    [
        ["/tmp/x.deb"],
        ["https://example.com/x.deb"],
        ["-o", "APT::Get::AllowUnauthenticated=1"],
        ["jq=1.7"],
        ["jq:amd64"],
        ["../jq"],
        ["Jq"],
        ["jq", "--reinstall"],
        [],
    ],
)
def test_anything_but_package_names_is_refused(args: list[str]) -> None:
    result = subprocess.run(
        ["bash", str(SCRIPT), *args], capture_output=True, text=True, check=False
    )
    assert result.returncode == 2
    assert "apt-install" in result.stderr
