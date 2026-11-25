"""Changing a running machine's egress allowlist in place, so a grant doesn't restart it.

The SDK has no call for it; the CLI bundled with it does (``smolvm machine update``), and
applies the change from the next connection or lookup of a machine started with an
allowlist. A host taken off it loses the addresses its lookups taught smol.
"""

from __future__ import annotations

import asyncio
import logging
from importlib.resources import files

logger = logging.getLogger(__name__)

_TIMEOUT_S = 30.0


def _cli() -> str:
    return str(files("smol") / "smol-vmm")


async def set_allowlist(machine: str, hosts: tuple[str, ...]) -> bool:
    """Replace ``machine``'s allowlist with ``hosts``; False when it couldn't be changed."""
    args = ["machine", "update", "--name", machine, "--reset-allow-list"]
    for host in hosts:
        args += ["--allow-host", host]
    try:
        process = await asyncio.create_subprocess_exec(
            _cli(), *args, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE
        )
        out, err = await asyncio.wait_for(process.communicate(), _TIMEOUT_S)
    except OSError, TimeoutError:
        logger.warning("vm: could not run the allowlist update for %s", machine, exc_info=True)
        return False
    if process.returncode != 0 or b"applies now" not in out + err:
        logger.warning(
            "vm: the allowlist update for %s did not apply live: %s",
            machine,
            (out + err).decode(errors="replace").strip()[-400:],
        )
        return False
    return True
