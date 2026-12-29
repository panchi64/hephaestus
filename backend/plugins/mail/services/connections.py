"""The live connection to each account's provider: which adapter speaks to it, and when that has
to be rebuilt."""

from __future__ import annotations

from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass

from core.keyed_locks import KeyedLocks
from core.vault import Vault

from ..models import PROVIDER_GMAIL, PROVIDER_GRAPH, PROVIDER_IMAP, PROVIDER_JMAP, MailAccount
from .accounts import AccountStore
from .errors import MailUnavailableError
from .fixture import PROVIDER_FIXTURE, FixtureTransport
from .gmail import GmailTransport
from .graph import GraphTransport
from .imap import ImapTransport
from .jmap import JmapTransport
from .models import AccountSpec
from .oauth import MailSecrets
from .transport import MailTransport

_TRANSPORTS: dict[str, Callable[[AccountSpec], MailTransport]] = {
    PROVIDER_IMAP: ImapTransport,
    PROVIDER_JMAP: JmapTransport,
    PROVIDER_GMAIL: GmailTransport,
    PROVIDER_GRAPH: GraphTransport,
}


@dataclass(frozen=True, slots=True)
class LiveTransport:
    """A built adapter with the credentials it was built with, which show when the account's
    have changed since: an adapter keeps the secret it was constructed with."""

    transport: MailTransport
    credentials: tuple[str | None, str | None]


class Connections:
    def __init__(
        self,
        accounts: AccountStore,
        secrets: MailSecrets,
        vault: Vault,
        *,
        fixture_mailboxes: bool = False,
    ) -> None:
        """``fixture_mailboxes`` adds the file-backed provider, for the dev instance only."""
        self._accounts: AccountStore = accounts
        self._secrets: MailSecrets = secrets
        self._vault: Vault = vault
        self._providers: dict[str, Callable[[AccountSpec], MailTransport]] = {
            **_TRANSPORTS,
            **({PROVIDER_FIXTURE: FixtureTransport} if fixture_mailboxes else {}),
        }
        self._locks: KeyedLocks[str] = KeyedLocks()
        #: By account id.
        self.live: dict[str, LiveTransport] = {}

    def supports(self, provider: str) -> bool:
        return provider in self._providers

    async def open(self, account: MailAccount) -> MailTransport:
        """The adapter for ``account``, rebuilt whenever its credentials have rotated.

        Credentials are resolved on every call, before the cache is looked at: only
        :meth:`MailSecrets.open_access` notices an expiring access token and refreshes it.
        """
        # One at a time per account: two refreshes at once spend the same refresh token, and
        # with a provider that rotates them the loser stores one that no longer works.
        async with self._locks.holding(account.id):
            # Read again under the lock: the caller's row predates whatever an earlier
            # holder re-sealed. An account not stored yet is used as given.
            account = await self._accounts.stored(account.id) or account
            password, access_token = await self._secrets.open_access(account)
            if not password and not access_token:
                raise MailUnavailableError("this account has no stored credentials")
            credentials = (password, access_token)
            live = self.live.get(account.id)
            if live is not None and live.credentials == credentials:
                return live.transport
            await self.drop(account.id)
            spec = AccountSpec(
                account_id=account.id,
                address=self._vault.decrypt_str(account.address_enc),
                provider=account.provider,
                auth_kind=account.auth_kind,
                config=dict(account.config or {}),
                password=password,
                access_token=access_token,
            )
            transport = self._providers[account.provider](spec)
            self.live[account.id] = LiveTransport(transport, credentials)
            return transport

    async def drop(self, account_id: str) -> None:
        live = self.live.pop(account_id, None)
        if live is not None:
            with suppress(Exception):
                await live.transport.close()

    async def close(self) -> None:
        for account_id in list(self.live):
            await self.drop(account_id)
