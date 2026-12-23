"""Calls that reach an account with an expired token together refresh it once."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import NoReturn

import pytest
from sqlmodel import Session

from core.db import in_session, init_db, make_engine
from core.vault import Vault
from harness.discovery import discover_manifests
from plugins.mail.models import AUTH_OAUTH, PROVIDER_GMAIL, MailAccount
from plugins.mail.services import oauth
from plugins.mail.services import service as mail_service
from plugins.mail.services.models import AccountSpec
from plugins.mail.services.oauth import TokenBundle
from plugins.mail.services.service import MailService
from services.credential_store import CredentialStore
from tests.mail_fakes import FakeTransport

OWNER = "operator"


class _NoModels:
    async def resolve_background(self, **_kwargs: object) -> NoReturn:
        raise RuntimeError("no utility model configured")


async def test_two_calls_holding_rows_read_before_a_refresh_spend_one_refresh_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    _ = discover_manifests()
    spent: list[str] = []

    async def refresh(_provider: object, *, refresh_token: str, **_rest: object) -> TokenBundle:
        spent.append(refresh_token)
        await asyncio.sleep(0.02)
        return TokenBundle(access_token="a2", refresh_token="rt-2", expires_at=4e9)

    def build(_spec: AccountSpec) -> FakeTransport:
        return FakeTransport()

    monkeypatch.setattr(oauth, "refresh_tokens", refresh)
    monkeypatch.setattr(mail_service, "_TRANSPORTS", {PROVIDER_GMAIL: build})
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    credentials = CredentialStore(engine, vault)
    await credentials.set_key(OWNER, "google_oauth", "secret")
    service = MailService(engine, vault, credentials, _NoModels())
    account = MailAccount(
        owner_id=OWNER,
        name="p",
        address_enc=vault.encrypt_str("o@example.com"),
        provider=PROVIDER_GMAIL,
        auth_kind=AUTH_OAUTH,
        config={"oauth_provider": "google", "oauth_client_id": "c"},
        secret_enc=service.secrets.seal_bundle(TokenBundle("a1", "rt-1", 1e9)),
    )

    def add(session: Session) -> None:
        session.add(account)

    await in_session(engine, add)
    first = await service.row(OWNER, account.id)
    second = await service.row(OWNER, account.id)

    one, other = await asyncio.gather(service.transport(first), service.transport(second))

    assert spent == ["rt-1"]
    assert one is other
