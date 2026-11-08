"""The Private area's own encrypted container: private threads' session folders, mounted
only while the area is open.

It is a second volume under the vault's ``private`` subkey. Opening the area mounts it and
moves any private thread's folder still outside into it; closing the area, locking the vault
or stopping releases every private thread's machine first, since those mount it, then
unmounts it. Only a private thread's machine ever mounts it (``tools/home.py``).
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterable

from core.volume import EncryptedVolume, close_volume, open_volume
from services.home.scratch import ScratchDirs

type Release = Callable[[str], Awaitable[None]]


class PrivateContainer:
    def __init__(
        self,
        volume: EncryptedVolume,
        key: Callable[[], bytes],
        scratch: ScratchDirs,
        *,
        release: Release | None = None,
    ) -> None:
        """``release`` ends one thread's machine and those of the agents it delegated to."""
        self._volume: EncryptedVolume = volume
        self._key: Callable[[], bytes] = key
        self._scratch: ScratchDirs = scratch
        self._release: Release | None = release
        self._lock: asyncio.Lock = asyncio.Lock()

    @property
    def is_open(self) -> bool:
        return self._volume.is_mounted()

    async def open(self) -> None:
        async with self._lock:
            if self.is_open:
                return
            await open_volume(self._volume, self._key())
            self._scratch.opened_private(True)
            await self._settle(self._scratch.private_keys())

    async def close(self) -> None:
        async with self._lock:
            if not self.is_open:
                return
            self._scratch.opened_private(False)
            await self._release_all(self._scratch.private_keys())
            await close_volume(self._volume)

    async def take_in_strays(self) -> None:
        """Move private threads' folders left among the ordinary ones in, where every other
        chat's ``~/sessions`` would show them, without opening the area."""
        if await asyncio.to_thread(self._scratch.strays):
            await self.open()
            await self.close()

    async def filed(self, keys: Iterable[str]) -> None:
        """Move the folders of threads just filed in or out, their machines released first."""
        async with self._lock:
            if self.is_open:
                await self._settle(keys)

    async def _settle(self, keys: Iterable[str]) -> None:
        await self._release_all(keys)
        await asyncio.to_thread(self._scratch.settle)

    async def _release_all(self, keys: Iterable[str]) -> None:
        if self._release is None:
            return
        for key in list(keys):
            await self._release(key)
