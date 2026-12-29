"""The connected mail accounts as they are stored."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import Engine
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from core.db import in_session
from core.exceptions import NotFoundError
from core.vault import Vault
from models._fields import utcnow

from ..models import AUTH_OAUTH, AUTH_PASSWORD, MailAccount
from .errors import MailConflictError, MailError
from .oauth import MailSecrets, TokenBundle

#: The config keys that decide which mailbox an account reads.
_MAILBOX_KEYS = ("imap_host", "username", "session_url", "jmap_account_id")


def _name_taken(name: str) -> MailConflictError:
    return MailConflictError(f"another account is already named {name!r}; pick a different name")


@dataclass(frozen=True, slots=True)
class AccountView:
    """An account as every read returns it — **never** carrying the secret."""

    id: str
    name: str
    address: str
    provider: str
    auth_kind: str
    config: dict[str, object]
    enabled: bool
    status: str
    error_detail: str | None
    last_synced_at: datetime | None
    has_secret: bool


class AccountStore:
    def __init__(self, engine: Engine, vault: Vault, secrets: MailSecrets) -> None:
        self._engine: Engine = engine
        self._vault: Vault = vault
        self._secrets: MailSecrets = secrets

    # --- reads ----------------------------------------------------------------

    async def row(self, owner_id: str, account_id: str) -> MailAccount:
        row = await self.stored(account_id)
        if row is None or row.owner_id != owner_id:
            raise NotFoundError(f"no such mail account: {account_id}")
        return row

    async def stored(self, account_id: str) -> MailAccount | None:
        return await in_session(self._engine, lambda session: session.get(MailAccount, account_id))

    async def rows(self, owner_id: str | None = None) -> list[MailAccount]:
        """One owner's accounts, or everyone's."""

        def work(session: Session) -> list[MailAccount]:
            query = select(MailAccount)
            if owner_id is not None:
                query = query.where(MailAccount.owner_id == owner_id)
            return list(session.exec(query.order_by(col(MailAccount.created_at))).all())

        return await in_session(self._engine, work)

    async def any_active(self, owner_id: str) -> bool:
        """Whether any account is in use (not paused). Asked on every turn, and has to be
        answerable while the vault is locked, so nothing is decrypted."""

        def work(session: Session) -> bool:
            query = (
                select(MailAccount.id)
                .where(MailAccount.owner_id == owner_id, col(MailAccount.enabled).is_(True))
                .limit(1)
            )
            return session.exec(query).first() is not None

        return await in_session(self._engine, work)

    async def require_active(self, owner_id: str, account_id: str) -> None:
        """Refuse a paused account, which the agent must leave alone."""
        account = await self.row(owner_id, account_id)
        if not account.enabled:
            raise MailError(
                f"the account {account.name!r} is paused; it can be resumed on the Email screen"
            )

    def view(self, row: MailAccount) -> AccountView:
        return AccountView(
            id=row.id,
            name=row.name,
            address=self._vault.decrypt_str(row.address_enc),
            provider=row.provider,
            auth_kind=row.auth_kind,
            config=dict(row.config or {}),
            enabled=row.enabled,
            status=row.last_status or "untested",
            error_detail=row.last_error_detail,
            last_synced_at=row.last_synced_at,
            has_secret=row.secret_enc is not None,
        )

    # --- writes ---------------------------------------------------------------

    async def create(
        self,
        owner_id: str,
        *,
        name: str,
        address: str,
        provider: str,
        config: dict[str, object] | None,
        password: str | None,
        tokens: TokenBundle | None,
    ) -> MailAccount:
        """Store an account. One of ``password``/``tokens`` is its secret, sealed here."""
        secret_enc = None
        if tokens is not None:
            secret_enc = self._secrets.seal_bundle(tokens)
        elif password:
            secret_enc = self._secrets.seal_password(password)
        account = MailAccount(
            owner_id=owner_id,
            name=name,
            address_enc=self._vault.encrypt_str(address),
            provider=provider,
            auth_kind=AUTH_OAUTH if tokens is not None else AUTH_PASSWORD,
            config=config or {},
            secret_enc=secret_enc,
            last_status="untested",
        )
        try:
            await in_session(self._engine, lambda session: session.add(account))
        except IntegrityError as exc:
            raise _name_taken(name) from exc
        return account

    async def update(
        self,
        owner_id: str,
        account_id: str,
        *,
        name: str | None,
        address: str | None,
        config: dict[str, object] | None,
        password: str | None,
        tokens: TokenBundle | None,
        enabled: bool | None,
    ) -> tuple[MailAccount, bool]:
        """Change an account. Also returns whether it now points at another mailbox."""
        row = await self.row(owner_id, account_id)
        updates: dict[str, object] = {"updated_at": utcnow()}
        moved = config is not None and any(
            config.get(key) != (row.config or {}).get(key) for key in _MAILBOX_KEYS
        )
        if name is not None:
            updates["name"] = name
        if address is not None and address != self._vault.decrypt_str(row.address_enc):
            updates["address_enc"] = self._vault.encrypt_str(address)
            moved = True
        if config is not None:
            updates["config"] = config
        if enabled is not None:
            updates["enabled"] = enabled
        if tokens is not None:
            updates["secret_enc"] = self._secrets.seal_bundle(tokens)
            updates["auth_kind"] = AUTH_OAUTH
        elif password:
            updates["secret_enc"] = self._secrets.seal_password(password)
            updates["auth_kind"] = AUTH_PASSWORD
        if moved:
            updates["unfinished_renames_enc"] = None

        def work(session: Session) -> MailAccount:
            stored = session.get(MailAccount, row.id)
            if stored is None:
                # Deleted since `row` was read above.
                raise NotFoundError(f"mail account {account_id!r} not found")
            for field, value in updates.items():
                setattr(stored, field, value)
            session.add(stored)
            return stored

        try:
            return await in_session(self._engine, work), moved
        except IntegrityError as exc:
            raise _name_taken(name or row.name) from exc

    async def delete(self, owner_id: str, account_id: str) -> None:
        row = await self.row(owner_id, account_id)

        def work(session: Session) -> None:
            stored = session.get(MailAccount, row.id)
            if stored is not None:
                session.delete(stored)

        await in_session(self._engine, work)

    async def record_health(
        self, account_id: str, status: str, detail: str | None, *, synced: bool = False
    ) -> None:
        def work(session: Session) -> None:
            row = session.get(MailAccount, account_id)
            if row is None:
                return
            row.last_status = status
            row.last_error_detail = detail
            if synced:
                row.last_synced_at = utcnow()
            session.add(row)

        await in_session(self._engine, work)
