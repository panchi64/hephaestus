"""Signing in to a Google or Microsoft mailbox, from the consent page to a stored account.

The browser comes back from the consent page to the app's own Email page, which hands the
code to the backend over the operator's signed-in API. No route here is public, and a
``state`` nobody started is refused.
"""

from __future__ import annotations

import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass

import httpx2

from core.exceptions import NotFoundError
from services.credential_store import CredentialStore, known_services
from services.settings_store import SettingsStore

from ..models import AUTH_OAUTH, PROVIDER_GMAIL, PROVIDER_GRAPH
from .accounts import AccountView
from .errors import MailAuthError, MailConflictError, MailError
from .gmail import GmailTransport
from .graph import GraphTransport
from .models import AccountSpec
from .oauth import PROVIDERS, OAuthProvider, TokenBundle, authorization_url, exchange_code
from .service import MailService

#: How long the operator has to get through the consent page.
SIGN_IN_TTL_S = 600.0

#: The app page the consent page returns to.
RETURN_PATH = "/email"

_MAILBOXES: dict[str, tuple[str, type[GmailTransport | GraphTransport]]] = {
    "google": (PROVIDER_GMAIL, GmailTransport),
    "microsoft": (PROVIDER_GRAPH, GraphTransport),
}


@dataclass(frozen=True, slots=True)
class OAuthClientView:
    """One service's OAuth client as the setup form shows it, without the secret."""

    service: str
    label: str
    client_id: str
    has_secret: bool
    console_url: str


@dataclass(frozen=True, slots=True)
class _Pending:
    provider: OAuthProvider
    client_id: str
    redirect_uri: str
    code_verifier: str
    name: str
    account_id: str | None
    expires_at: float


class MailSignIn:
    """The OAuth clients, and the sign-ins waiting on a consent page. Those live in memory,
    so a lock or a restart ends them."""

    def __init__(
        self,
        mail: MailService,
        settings: SettingsStore,
        credentials: CredentialStore,
        *,
        origins: list[str],
        http: httpx2.AsyncClient | None = None,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._mail: MailService = mail
        self._settings: SettingsStore = settings
        self._credentials: CredentialStore = credentials
        self._origins: frozenset[str] = frozenset(origin.rstrip("/") for origin in origins)
        self._http: httpx2.AsyncClient | None = http
        self._clock: Callable[[], float] = clock
        self._pending: dict[tuple[str, str], _Pending] = {}

    # --- the OAuth client -------------------------------------------------------

    async def clients(self, owner_id: str) -> list[OAuthClientView]:
        stored = await self._credentials.status(owner_id)
        consoles = {service.id: service.docs_url for service in known_services()}
        return [
            OAuthClientView(
                service=provider.id,
                label=provider.label,
                client_id=await self._client_id(owner_id, provider),
                has_secret=stored.get(provider.credential_service, False),
                console_url=consoles.get(provider.credential_service, ""),
            )
            for provider in PROVIDERS.values()
        ]

    async def save_client(
        self, owner_id: str, service: str, *, client_id: str, client_secret: str | None
    ) -> None:
        """Store a service's OAuth client. Without a secret, the stored one stays."""
        provider = _provider(service)
        await self._settings.set(owner_id, _client_id_key(provider), client_id)
        if client_secret:
            _ = await self._credentials.set_key(
                owner_id, provider.credential_service, client_secret
            )

    # --- the sign-in ------------------------------------------------------------

    async def start(
        self,
        owner_id: str,
        service: str,
        *,
        origin: str,
        name: str = "",
        account_id: str | None = None,
    ) -> str:
        """Begin a sign-in and return the consent page's address. ``account_id``
        reconnects that account instead of adding one."""
        provider = _provider(service)
        origin = origin.rstrip("/")
        if origin not in self._origins:
            raise MailError(f"sign-in can't return to {origin!r}: the app isn't served there")
        client_id = await self._client_id(owner_id, provider)
        if not client_id or not await self._secret(owner_id, provider):
            raise MailError(f"save the {provider.label} OAuth client ID and secret first")
        if account_id is not None:
            account = await self._mail.get_account(owner_id, account_id)
            if account.provider != _MAILBOXES[provider.id][0]:
                raise MailError(f"{account.name!r} is not a {provider.label} account")
        elif name and any(a.name == name for a in await self._mail.list_accounts(owner_id)):
            raise MailConflictError(
                f"another account is already named {name!r}; pick a different name"
            )

        now = self._clock()
        self._pending = {k: p for k, p in self._pending.items() if p.expires_at > now}
        state = secrets.token_urlsafe(32)
        pending = _Pending(
            provider=provider,
            client_id=client_id,
            redirect_uri=f"{origin}{RETURN_PATH}",
            code_verifier=secrets.token_urlsafe(64),
            name=name,
            account_id=account_id,
            expires_at=now + SIGN_IN_TTL_S,
        )
        self._pending[owner_id, state] = pending
        return authorization_url(
            provider,
            client_id=client_id,
            redirect_uri=pending.redirect_uri,
            state=state,
            code_verifier=pending.code_verifier,
        )

    async def finish(self, owner_id: str, *, state: str, code: str) -> AccountView:
        """Trade the consent page's code for a connected account."""
        pending = self._pending.pop((owner_id, state), None)
        if pending is None or pending.expires_at <= self._clock():
            raise MailError("this sign-in has expired; start it again from the Email screen")
        provider = pending.provider
        tokens = await exchange_code(
            provider,
            client_id=pending.client_id,
            client_secret=await self._secret(owner_id, provider) or "",
            code=code,
            code_verifier=pending.code_verifier,
            redirect_uri=pending.redirect_uri,
            client=self._http,
        )
        _require_usable(provider, tokens)
        address = await self._address(provider, tokens)
        account = await self._store(owner_id, pending, address, tokens)
        # Reading the address is the same request a connection test makes.
        return await self._mail.mark_connected(owner_id, account.id)

    async def _store(
        self, owner_id: str, pending: _Pending, address: str, tokens: TokenBundle
    ) -> AccountView:
        kind = _MAILBOXES[pending.provider.id][0]
        accounts = await self._mail.list_accounts(owner_id)
        same = [a for a in accounts if a.provider == kind and a.address.lower() == address.lower()]
        if pending.account_id is not None:
            # Read again: it can have been removed while the consent page was open.
            target = await self._mail.get_account(owner_id, pending.account_id)
            if target.address.lower() != address.lower():
                raise MailError(
                    f"you signed in as {address}, but this account is {target.address}; "
                    + "reconnect with that address, or add the other one as a new account"
                )
        else:
            target = same[0] if same else None

        config: dict[str, object] = {
            **(target.config if target is not None else {}),
            "oauth_provider": pending.provider.id,
            "oauth_client_id": pending.client_id,
        }
        if target is not None:
            return await self._mail.update_account(
                owner_id, target.id, name=pending.name or None, config=config, tokens=tokens
            )
        name = pending.name or address
        if any(a.name == name for a in accounts):
            name = f"{name} ({pending.provider.label})"
        return await self._mail.create_account(
            owner_id, name=name, address=address, provider=kind, config=config, tokens=tokens
        )

    async def _address(self, provider: OAuthProvider, tokens: TokenBundle) -> str:
        kind, transport_type = _MAILBOXES[provider.id]
        transport = transport_type(
            AccountSpec(
                account_id="",
                address="",
                provider=kind,
                auth_kind=AUTH_OAUTH,
                access_token=tokens.access_token,
            ),
            client=self._http,
        )
        try:
            address = await transport.address()
        finally:
            await transport.close()
        if not address:
            raise MailError(f"{provider.label} did not say which mailbox this is")
        return address

    async def _client_id(self, owner_id: str, provider: OAuthProvider) -> str:
        return await self._settings.get(owner_id, _client_id_key(provider)) or ""

    async def _secret(self, owner_id: str, provider: OAuthProvider) -> str | None:
        return await self._credentials.get_secret(owner_id, provider.credential_service)


def _provider(service: str) -> OAuthProvider:
    provider = PROVIDERS.get(service)
    if provider is None:
        raise NotFoundError(f"no such sign-in service: {service}")
    return provider


def _client_id_key(provider: OAuthProvider) -> str:
    return f"mail.oauth.{provider.id}.client_id"


def _require_usable(provider: OAuthProvider, tokens: TokenBundle) -> None:
    """Refuse a grant that would connect now and fail later."""
    if not tokens.refresh_token:
        raise MailAuthError(
            f"{provider.label} gave no lasting access; remove Hephaestus from your "
            + f"{provider.label} account's connected apps and sign in again"
        )
    granted = set((tokens.scope or "").split())
    if provider.partial_consent and not granted.issuperset(provider.scopes):
        raise MailAuthError(
            f"{provider.label} was not allowed to share everything mail needs; sign in again "
            + "and tick both boxes, for reading and for sending"
        )
