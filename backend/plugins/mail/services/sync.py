"""Keeping the cache in step with the mail servers, off the request path.

Pulls run on a lock-aware :class:`~core.worker.WriteBehindWorker`: they open sealed credentials
and seal message content, so while the vault is locked they wait rather than fail.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass

from core.exceptions import NotFoundError
from core.tasks import STOP_TIMEOUT_S, cancel_and_wait
from core.vault import Vault
from core.worker import WriteBehindWorker

from ..models import MailAccount
from .accounts import AccountStore
from .cache import MailCache
from .connections import Connections
from .errors import MailAuthError, MailError, MailUnavailableError
from .message_rows import MessageDetail
from .models import ROLE_INBOX
from .transport import MailTransport
from .triage import MailTriage

logger = logging.getLogger(__name__)

# How long a cached folder listing is served without consulting the provider
# (`EMAIL-5`/`XC-PERF-4`).
CACHE_TTL_S = 60.0
# How often the background loop pulls each enabled account.
SYNC_INTERVAL_S = 300.0
# How many of a folder's cached messages each sync asks the provider about, newest first.
CHECK_LIMIT = 200


@dataclass(frozen=True, slots=True)
class SyncJob:
    """One account's folder, queued for a background pull. Carries ids only — the rows
    are re-read on each attempt, so a retry after a vault park sees current state."""

    owner_id: str
    account_id: str
    folder: str | None = None


class MailSync:
    def __init__(
        self,
        accounts: AccountStore,
        connections: Connections,
        cache: MailCache,
        triage: MailTriage,
        vault: Vault,
        *,
        read: Callable[[str, str], Awaitable[MessageDetail]],
        cache_ttl_s: float = CACHE_TTL_S,
        interval_s: float = SYNC_INTERVAL_S,
    ) -> None:
        """``read`` opens a message by owner and id, with its body."""
        self._accounts: AccountStore = accounts
        self._connections: Connections = connections
        self._cache: MailCache = cache
        self._triage: MailTriage = triage
        self._read: Callable[[str, str], Awaitable[MessageDetail]] = read
        self._cache_ttl_s: float = cache_ttl_s
        self._interval_s: float = interval_s
        # Keyed by the *requested* folder, "" for the account's default, so the window a
        # listing checks and the one a pull stamps are the same.
        self._refreshed: dict[tuple[str, str], float] = {}
        self._worker: WriteBehindWorker[SyncJob] = WriteBehindWorker(
            self._run, name="mail-sync", unlocked=vault.unlocked_event
        )
        self._loop_task: asyncio.Task[None] | None = None

    async def start(self) -> None:
        await self._worker.start()
        self._loop_task = asyncio.create_task(self._loop(), name="mail-sync-loop")

    async def stop(self) -> None:
        await cancel_and_wait(self._loop_task, STOP_TIMEOUT_S)
        await self._worker.stop()

    def queue(self, owner_id: str, account_id: str, folder: str | None = None) -> None:
        """Ask for a background pull. Non-blocking — the request path never waits on it."""
        self._worker.submit(SyncJob(owner_id, account_id, folder))

    def stale(self, account_id: str, folder: str | None) -> bool:
        last = self._refreshed.get((account_id, folder or ""))
        return last is None or (time.monotonic() - last) > self._cache_ttl_s

    def expire(self, account_id: str) -> None:
        """Have every folder's next listing ask the provider, however recent the last was."""
        for key in [key for key in self._refreshed if key[0] == account_id]:
            del self._refreshed[key]

    async def pull(
        self, owner_id: str, account_id: str, folder: str | None, *, check: bool = True
    ) -> None:
        """Bring one folder's cache in line with the provider: what isn't cached among its
        newest messages is read, and with ``check``, what is cached is asked about, so that
        a label, a read mark or a deletion from another client shows here.

        An account that can't be reached or signed in to is marked failing until a pull
        works again.
        """
        account = await self._accounts.row(owner_id, account_id)
        try:
            await self._pull(account, folder, check=check)
        except (MailAuthError, MailUnavailableError) as exc:
            await self._accounts.record_health(account_id, "error", str(exc))
            raise

    async def _pull(self, account: MailAccount, folder: str | None, *, check: bool) -> None:
        transport = await self._connections.open(account)
        target = folder or await _default_folder(transport)
        if target is None:
            return
        known = await self._cache.known_uids(account.id, target)
        headers = await transport.list_messages(target, known=frozenset(known))
        _ = await self._cache.upsert_headers(account.owner_id, account.id, target, headers)
        if check:
            asked_at = time.monotonic()
            states = await transport.check(target, known[:CHECK_LIMIT])
            await self._cache.reconcile(account.id, target, states, asked_at=asked_at)
        self._refreshed[(account.id, folder or "")] = time.monotonic()
        await self._accounts.record_health(account.id, "ok", None, synced=True)

    async def _loop(self) -> None:
        while True:
            try:
                await asyncio.sleep(self._interval_s)
                for row in await self._accounts.rows():
                    if row.enabled:
                        self.queue(row.owner_id, row.id)
            except asyncio.CancelledError:
                raise
            except Exception:  # the loop must outlive one bad pass
                logger.warning("mail: scheduled sync pass failed", exc_info=True)

    async def _run(self, job: SyncJob) -> None:
        await self.pull(job.owner_id, job.account_id, job.folder)
        await self._triage_backlog(job.owner_id)

    async def _triage_backlog(self, owner_id: str) -> None:
        """Triage what the pull just cached (`EMAIL-2`). Each message needs its body, so
        this fetches one at a time — bounded by the cache's backlog limit."""
        for detail in await self._cache.untriaged(owner_id):
            try:
                full = await self._read(owner_id, detail.message.id)
            except MailError, NotFoundError:
                continue
            verdict = await self._triage.triage(owner_id, full)
            if verdict is None:
                return  # no model available — leave the rest untriaged, retry next pass
            await self._cache.apply_triage(
                detail.message.id,
                summary=verdict.summary,
                urgency=verdict.urgency,
                tags=list(verdict.categories),
                spam=verdict.spam,
                implied_events=[event.model_dump() for event in verdict.events],
            )


async def _default_folder(transport: MailTransport) -> str | None:
    """The account's inbox, or its first folder when the provider declares no role."""
    folders = await transport.list_folders()
    inbox = next((f for f in folders if f.role == ROLE_INBOX), None)
    if inbox is not None:
        return inbox.id
    return folders[0].id if folders else None
