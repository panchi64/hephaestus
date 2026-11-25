"""The execution-sandbox capability — value types and errors.

Agent code runs in the conversation's VM (:mod:`services.vm`), which mounts the host
folders live. It cannot read or modify other host files, processes or environment, and
reaches only the installation's egress allowlist plus the conversation's grants.
"""

from __future__ import annotations

import re
from pathlib import Path

from core.exceptions import HephaestusError

_SAFE = re.compile(r"[^A-Za-z0-9_.-]")


def safe_key(key: str) -> str:
    """A directory-safe token for a workspace key (leading char guaranteed).

    The egress policy derives a workspace's allowlist directory from the same key, so both
    must share this spelling.
    """
    return "s" + _SAFE.sub("-", key)


class SandboxError(HephaestusError):
    """An infrastructure failure, not a non-zero exit: the VM is down or still starting,
    or a workspace could not cross into it."""


def contained_path(root: Path, relpath: str, *, what: str = "path") -> Path:
    """Resolve ``relpath`` under ``root``, refusing anything that escapes it.

    Only for folders the VM can't write: the resolved path is used after the check, so a
    folder swapped for a link in between would redirect it. Under a VM-writable folder,
    use :mod:`services.home.within`. ``root`` is resolved too, so a symlinked workspace
    doesn't read as an escape from itself.
    """
    resolved_root = root.resolve()
    target = (root / relpath).resolve()
    if not target.is_relative_to(resolved_root):
        raise SandboxError(f"{what} escapes the sandbox workspace: {relpath!r}")
    return target
