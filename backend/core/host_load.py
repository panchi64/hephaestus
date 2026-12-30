"""How hard this computer is working: memory pressure, swap and CPU load.

Read from the kernel directly, with no subprocess, so it is cheap enough to do every couple
of seconds. A reading the platform doesn't offer is None.
"""

from __future__ import annotations

import ctypes
import os
import struct
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

type MemoryPressure = Literal["normal", "warning", "critical"]

#: Linux: the share of the last 10 s in which something, or everything, waited for memory.
_SOME_WAITED_PERCENT = 10.0
_ALL_WAITED_PERCENT = 10.0


@dataclass(frozen=True)
class HostReading:
    memory: MemoryPressure | None = None
    swap_used: int | None = None
    #: Runnable tasks per core, averaged over the last minute.
    load_per_core: float | None = None


def read_host() -> HostReading:
    """This computer's load now. Never raises."""
    if sys.platform == "darwin":
        return read_mac()
    if sys.platform == "linux":
        return HostReading(
            parse_pressure(_text("/proc/pressure/memory")),
            parse_swap(_text("/proc/meminfo")),
            _load_per_core(),
        )
    return HostReading()


def read_mac() -> HostReading:
    return HostReading(_mac_pressure(), _mac_swap(), _load_per_core())


def _load_per_core() -> float | None:
    try:
        return os.getloadavg()[0] / (os.cpu_count() or 1)
    except OSError:
        return None


def _sysctl(name: str, size: int) -> bytes | None:
    value = ctypes.create_string_buffer(size)
    length = ctypes.c_size_t(size)
    libc = ctypes.CDLL(None, use_errno=True)
    if libc.sysctlbyname(name.encode(), value, ctypes.byref(length), None, 0) != 0:
        return None
    return value.raw[: length.value]


def _mac_pressure() -> MemoryPressure | None:
    raw = _sysctl("kern.memorystatus_vm_pressure_level", 4)
    levels: dict[int, MemoryPressure] = {1: "normal", 2: "warning", 4: "critical"}
    return levels.get(int.from_bytes(raw, sys.byteorder)) if raw else None


def _mac_swap() -> int | None:
    # `struct xsw_usage`: total, available and used bytes, then the page size and a flag.
    raw = _sysctl("vm.swapusage", 32)
    if raw is None or len(raw) < 24:
        return None
    used: int = struct.unpack("=QQQ", raw[:24])[2]
    return used


def _text(path: str) -> str:
    try:
        return Path(path).read_text()
    except OSError:
        return ""


def parse_pressure(text: str) -> MemoryPressure | None:
    """Linux's ``/proc/pressure/memory`` as one of the three levels."""
    waited: dict[str, float] = {}
    for line in text.splitlines():
        kind, *fields = line.split()
        averages = [each.removeprefix("avg10=") for each in fields if each.startswith("avg10=")]
        if averages:
            waited[kind] = float(averages[0])
    if "some" not in waited:
        return None
    if waited.get("full", 0.0) >= _ALL_WAITED_PERCENT:
        return "critical"
    return "warning" if waited["some"] >= _SOME_WAITED_PERCENT else "normal"


def parse_swap(text: str) -> int | None:
    """The swap in use, in bytes, from Linux's ``/proc/meminfo``."""
    sizes = {
        name: int(rest.split()[0]) * 1024
        for name, _, rest in (line.partition(":") for line in text.splitlines())
        if name in ("SwapTotal", "SwapFree")
    }
    if len(sizes) < 2:
        return None
    return sizes["SwapTotal"] - sizes["SwapFree"]
