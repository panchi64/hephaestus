"""``MailService`` — the mail capability's facade (`EMAIL-1..5`).

The routes and the agent's tools talk to this one object. It carries out what spans several of
the parts it is made of (accounts, connections, cache, sync, suggested replies), and raises
domain errors only: the routes map them to HTTP, the tools decide retry-vs-degrade.
"""

from __future__ import annotations

from contextlib import suppress

from sqlalchemy import Engine

from core.vault import Vault
from services.credential_store import CredentialStore

from ..models import PROVIDER_IMAP, MailMessage
from .accounts import AccountStore, AccountView
from .cache import MailCache
from .connections import Connections
from .drafts import DraftStore, StyleProfileStore
from .errors import MailError
from .message_rows import MessageDetail, MessageView
from .models import MailAddress, MailFolder, OutgoingMail
from .oauth import MailSecrets, TokenBundle
from .ports import BackgroundModelSource, Notifier
from .replies import SuggestedReplies
from .style import MailStyle
from .sync import CACHE_TTL_S, SYNC_INTERVAL_S, MailSync
from .transport import MailTransport
from .triage import MailTriage


class MailService:
    def __init__(
        self,
        engine: Engine,
        vault: Vault,
        credentials: CredentialStore,
        registry: BackgroundModelSource,
        *,
        notifications: Notifier | None = None,
        cache_ttl_s: float = CACHE_TTL_S,
        sync_interval_s: float = SYNC_INTERVAL_S,
        fixture_mailboxes: bool = False,
    ) -> None:
        self.secrets: MailSecrets = MailSecrets(engine, vault, credentials)
        self.accounts: AccountStore = AccountStore(engine, vault, self.secrets)
        self.connections: Connections = Connections(
            self.accounts, self.secrets, vault, fixture_mailboxes=fixture_mailboxes
        )
        self.cache: MailCache = MailCache(engine, vault)
        self.drafts: DraftStore = DraftStore(engine, vault)
        self.profiles: StyleProfileStore = StyleProfileStore(engine, vault)
        self.triage: MailTriage = MailTriage(registry, notifications)
        self.replies: SuggestedReplies = SuggestedReplies(
            self.accounts,
            self.connections,
            self.cache,
            self.drafts,
            self.profiles,
            MailStyle(registry),
            read=self.read_message,
        )
        self.sync: MailSync = MailSync(
            self.accounts,
            self.connections,
            self.cache,
            self.triage,
            vault,
            read=self.read_message,
            cache_ttl_s=cache_ttl_s,
            interval_s=sync_interval_s,
        )

    async def start(self) -> None:
        await self.sync.start()

    async def stop(self) -> None:
        await self.sync.stop()
        await self.connections.close()

    async def list_accounts(self, owner_id: str) -> list[AccountView]:
        return [self.accounts.view(row) for row in await self.accounts.rows(owner_id)]

    async def get_account(self, owner_id: str, account_id: str) -> AccountView:
        return self.accounts.view(await self.accounts.row(owner_id, account_id))

    async def require_active_message(self, owner_id: str, message_id: str) -> None:
        """Refuse a message of a paused account, which the agent must leave alone."""
        message = await self.cache.row_for(owner_id, message_id)
        await self.accounts.require_active(owner_id, message.account_id)

    async def create_account(
        self,
        owner_id: str,
        *,
        name: str,
        address: str,
        provider: str = PROVIDER_IMAP,
        config: dict[str, object] | None = None,
        password: str | None = None,
        tokens: TokenBundle | None = None,
    ) -> AccountView:
        """Connect a mailbox. Exactly one of ``password``/``tokens`` supplies the secret,
        which is never read back out to a caller."""
        if not self.connections.supports(provider):
            raise MailError(f"unsupported mail provider: {provider!r}")
        account = await self.accounts.create(
            owner_id,
            name=name,
            address=address,
            provider=provider,
            config=config,
            password=password,
            tokens=tokens,
        )
        return self.accounts.view(account)

    async def update_account(
        self,
        owner_id: str,
        account_id: str,
        *,
        name: str | None = None,
        address: str | None = None,
        config: dict[str, object] | None = None,
        password: str | None = None,
        tokens: TokenBundle | None = None,
        enabled: bool | None = None,
    ) -> AccountView:
        """Change an account. Pointing it at another mailbox drops its cached mail, whose
        message ids mean nothing there."""
        updated, moved = await self.accounts.update(
            owner_id,
            account_id,
            name=name,
            address=address,
            config=config,
            password=password,
            tokens=tokens,
            enabled=enabled,
        )
        await self.connections.drop(account_id)
        if moved:
            await self.cache.forget_account(account_id)
            self.sync.expire(account_id)
        return self.accounts.view(updated)

    async def delete_account(self, owner_id: str, account_id: str) -> None:
        await self.accounts.delete(owner_id, account_id)
        await self.connections.drop(account_id)

    async def probe_account(self, owner_id: str, account_id: str) -> AccountView:
        """Test the connection and record the outcome as operator-facing health
        (`XC-DEG-3`). Never raises for a *connection* problem — a failed probe is a
        result, and the recorded status is what the operator reads."""
        row = await self.accounts.row(owner_id, account_id)
        status, detail = "ok", None
        try:
            await (await self.connections.open(row)).probe()
        except MailError as exc:
            status, detail = "error", str(exc)
            await self.connections.drop(account_id)
        await self.accounts.record_health(account_id, status, detail)
        return await self.get_account(owner_id, account_id)

    async def mark_connected(self, owner_id: str, account_id: str) -> AccountView:
        """Record a connection something else has just proved, as a sign-in does."""
        await self.accounts.record_health(account_id, "ok", None)
        return await self.get_account(owner_id, account_id)

    async def transport(self, owner_id: str, account_id: str) -> MailTransport:
        return await self.connections.open(await self.accounts.row(owner_id, account_id))

    async def list_folders(self, owner_id: str, account_id: str) -> list[MailFolder]:
        return await (await self.transport(owner_id, account_id)).list_folders()

    async def list_messages(
        self,
        owner_id: str,
        *,
        account_id: str | None = None,
        folder: str | None = None,
        limit: int = 50,
        unread_only: bool = False,
        include_spam: bool = False,
        active_only: bool = False,
        refresh: bool = False,
    ) -> list[MessageView]:
        """The inbox listing. Served from the cache; the provider is consulted only when
        the window has lapsed or ``refresh`` forces it, and a provider that can't be
        reached degrades to the cache rather than erroring (`XC-DEG-3`).

        Only ``refresh`` waits for the messages already cached to be checked. Otherwise that
        is queued, since it can take a request per message. A paused account's provider is
        left alone but for a ``refresh``, which the operator asks for."""
        if account_id is not None and (
            refresh
            or (
                self.sync.stale(account_id, folder)
                and (await self.accounts.row(owner_id, account_id)).enabled
            )
        ):
            with suppress(MailError):
                await self.sync.pull(owner_id, account_id, folder, check=refresh)
                if not refresh:
                    self.sync.queue(owner_id, account_id, folder)
        return await self.cache.list_messages(
            owner_id,
            account_id=account_id,
            folder=folder,
            limit=limit,
            unread_only=unread_only,
            include_spam=include_spam,
            active_only=active_only,
        )

    async def read_message(self, owner_id: str, message_id: str) -> MessageDetail:
        """Open a message. The body is fetched from the provider the first time and
        cached with its `EMAIL-4` split, so re-opening it costs nothing."""
        detail = await self.cache.get(owner_id, message_id)
        if detail.body:
            return detail
        row, transport = await self._reach(owner_id, message_id)
        await self.cache.store_body(message_id, await transport.fetch(row.folder, row.uid))
        return await self.cache.get(owner_id, message_id)

    async def set_flags(
        self,
        owner_id: str,
        message_id: str,
        *,
        seen: bool | None = None,
        flagged: bool | None = None,
    ) -> None:
        """Write a flag remotely, then locally — the remote write is authoritative, so a
        failure leaves the cache honest rather than showing a state the server rejected."""
        row, transport = await self._reach(owner_id, message_id)
        await transport.flag(row.folder, row.uid, seen=seen, flagged=flagged)
        await self.cache.set_flags(message_id, seen=seen, flagged=flagged)

    async def move_message(self, owner_id: str, message_id: str, destination: str) -> None:
        row, transport = await self._reach(owner_id, message_id)
        await transport.move(row.folder, row.uid, destination)
        await self.cache.forget(message_id)
        # Whether its copies under other labels are still there is the provider's to say.
        self.sync.expire(row.account_id)

    async def delete_message(self, owner_id: str, message_id: str) -> None:
        row, transport = await self._reach(owner_id, message_id)
        await transport.delete(row.folder, row.uid)
        await self.cache.forget(message_id, everywhere=True)

    async def _reach(self, owner_id: str, message_id: str) -> tuple[MailMessage, MailTransport]:
        """A cached message's row, and the connection to the mailbox it is in."""
        row = await self.cache.row_for(owner_id, message_id)
        return row, await self.transport(owner_id, row.account_id)

    async def send(
        self,
        owner_id: str,
        account_id: str,
        *,
        to: list[str],
        subject: str,
        body: str,
        cc: list[str] | None = None,
        bcc: list[str] | None = None,
        in_reply_to: str | None = None,
    ) -> str:
        """Send a message. **The approval gate for this lives above** — in the agent's
        tool (`AE-3.1`) — because an operator pressing Send in the UI has already
        consented, while the model asking to must be asked."""
        if not to:
            raise MailError("a message needs at least one recipient")
        transport = await self.transport(owner_id, account_id)
        message = OutgoingMail(
            to=tuple(MailAddress(address=address) for address in to),
            cc=tuple(MailAddress(address=address) for address in cc or ()),
            bcc=tuple(MailAddress(address=address) for address in bcc or ()),
            subject=subject,
            body=body,
            in_reply_to=in_reply_to,
        )
        return await transport.send(message)

    async def reply_recipients(
        self,
        owner_id: str,
        original: MessageDetail,
        *,
        reply_all: bool = False,
        cc: list[str] | None = None,
    ) -> tuple[list[str], list[str]]:
        """Who a reply goes to and who it copies: the sender, and with ``reply_all`` everyone
        else on the original but the account itself. ``cc`` is copied either way."""
        message = original.message
        copied: list[str] = []
        if reply_all:
            account = await self.get_account(owner_id, message.account_id)
            own = account.address.casefold()
            copied = [a for a in (*message.to, *original.cc) if a.casefold() != own]
        # Keyed without case, so an address written two ways is copied once.
        unique: dict[str, str] = {}
        for address in (*copied, *(cc or ())):
            _ = unique.setdefault(address.casefold(), address)
        _ = unique.pop(message.from_address.casefold(), None)
        return [message.from_address], list(unique.values())

    async def reply(
        self,
        owner_id: str,
        message_id: str,
        body: str,
        *,
        reply_all: bool = False,
        cc: list[str] | None = None,
    ) -> str:
        """Reply to a cached message, threading it and quoting nothing the operator
        didn't write."""
        detail = await self.cache.get(owner_id, message_id)
        message = detail.message
        recipients, copied = await self.reply_recipients(
            owner_id, detail, reply_all=reply_all, cc=cc
        )
        subject = message.subject
        if not subject.lower().startswith("re:"):
            subject = f"Re: {subject}".strip()
        return await self.send(
            owner_id,
            message.account_id,
            to=recipients,
            cc=copied,
            subject=subject,
            body=body,
            in_reply_to=message.message_id,
        )
