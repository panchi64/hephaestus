"""Signing in to Google and Microsoft mailboxes, against a stand-in for both services."""

from __future__ import annotations

import base64
import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import NoReturn
from urllib.parse import parse_qs, urlparse

import httpx2
import pytest
from pydantic import JsonValue

from core.db import init_db, make_engine
from core.exceptions import NotFoundError
from core.vault import Vault
from plugins.mail.services.errors import MailAuthError, MailConflictError, MailError
from plugins.mail.services.oauth import PROVIDERS
from plugins.mail.services.service import MailService
from plugins.mail.services.signin import SIGN_IN_TTL_S, MailSignIn
from services.credential_store import CredentialStore
from services.settings_store import SettingsStore

from ._helpers import client_app
from ._json import json_body, json_list, obj

OWNER = "operator"
ORIGIN = "http://localhost:5173"
GOOGLE_SCOPES = " ".join(PROVIDERS["google"].scopes)


class _NoModels:
    async def resolve_background(self, **_kwargs: object) -> NoReturn:
        raise RuntimeError("no background model configured")


@dataclass
class _World:
    """The app's side, the services' side, and the clock between them."""

    mail: MailService
    sign_in: MailSignIn
    tokens: dict[str, JsonValue]
    profile: dict[str, JsonValue]
    forms: list[dict[str, list[str]]] = field(default_factory=list[dict[str, list[str]]])
    token_status: int = 200
    now: float = 0.0

    async def begin(self, service: str = "google", **kwargs: str) -> dict[str, str]:
        url = await self.sign_in.start(OWNER, service, origin=ORIGIN, **kwargs)
        return {key: values[0] for key, values in parse_qs(urlparse(url).query).items()}


@pytest.fixture
async def world(tmp_path: Path) -> _World:
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    credentials = CredentialStore(engine, vault)
    mail = MailService(engine, vault, credentials, _NoModels())

    def handler(request: httpx2.Request) -> httpx2.Response:
        if request.method == "POST":
            made.forms.append(parse_qs(request.content.decode()))
            return httpx2.Response(made.token_status, json=made.tokens)
        assert request.headers["authorization"] == "Bearer at"
        return httpx2.Response(200, json=made.profile)

    sign_in = MailSignIn(
        mail,
        SettingsStore(engine),
        credentials,
        origins=[ORIGIN],
        http=httpx2.AsyncClient(transport=httpx2.MockTransport(handler)),
        clock=lambda: made.now,
    )
    made = _World(
        mail=mail,
        sign_in=sign_in,
        tokens={
            "access_token": "at",
            "refresh_token": "rt",
            "expires_in": 3600,
            "scope": GOOGLE_SCOPES,
        },
        profile={"emailAddress": "ada@example.org"},
    )
    for service in PROVIDERS:
        await sign_in.save_client(OWNER, service, client_id="cid", client_secret="sec")
    return made


async def test_a_google_sign_in_becomes_a_connected_account(world: _World):
    asked = await world.begin(name="Personal")
    assert asked["redirect_uri"] == f"{ORIGIN}/email"
    account = await world.sign_in.finish(OWNER, state=asked["state"], code="code-1")

    assert (account.name, account.address) == ("Personal", "ada@example.org")
    assert (account.provider, account.auth_kind, account.status) == ("gmail", "oauth", "ok")
    # What a token refresh reads back.
    assert account.config == {"oauth_provider": "google", "oauth_client_id": "cid"}

    [form] = world.forms
    assert form["redirect_uri"] == [f"{ORIGIN}/email"]
    challenge = hashlib.sha256(form["code_verifier"][0].encode()).digest()
    assert asked["code_challenge_method"] == "S256"
    assert asked["code_challenge"] == base64.urlsafe_b64encode(challenge).rstrip(b"=").decode()


@pytest.mark.parametrize(
    "profile",
    [
        {"mail": "ada@example.org", "userPrincipalName": "ada@tenant.example"},
        {"mail": None, "userPrincipalName": "ada@example.org"},
    ],
)
async def test_a_microsoft_sign_in_finds_the_address(world: _World, profile: dict[str, JsonValue]):
    world.profile = profile
    world.tokens["scope"] = "Mail.ReadWrite Mail.Send User.Read"
    asked = await world.begin("microsoft")
    account = await world.sign_in.finish(OWNER, state=asked["state"], code="c")
    assert (account.name, account.provider) == ("ada@example.org", "graph")


async def test_a_state_works_once_and_not_for_long(world: _World):
    asked = await world.begin()
    _ = await world.sign_in.finish(OWNER, state=asked["state"], code="c")
    late = await world.begin()
    world.now += SIGN_IN_TTL_S
    for state in (asked["state"], late["state"], "never-started"):
        with pytest.raises(MailError, match="expired"):
            _ = await world.sign_in.finish(OWNER, state=state, code="c")
    assert len(world.forms) == 1


async def test_a_sign_in_only_returns_to_the_app(world: _World):
    with pytest.raises(MailError, match="can't return to"):
        _ = await world.sign_in.start(OWNER, "google", origin="https://evil.example")


async def test_a_grant_that_would_fail_later_is_refused(world: _World):
    world.tokens["scope"] = PROVIDERS["google"].scopes[0]
    asked = await world.begin()
    with pytest.raises(MailAuthError, match="tick both"):
        _ = await world.sign_in.finish(OWNER, state=asked["state"], code="c")

    world.tokens = {"access_token": "at", "scope": GOOGLE_SCOPES}
    asked = await world.begin()
    with pytest.raises(MailAuthError, match="no lasting access"):
        _ = await world.sign_in.finish(OWNER, state=asked["state"], code="c")
    assert await world.mail.list_accounts(OWNER) == []


async def test_a_wrong_client_secret_says_so(world: _World):
    world.token_status, world.tokens = 401, {"error": "invalid_client"}
    asked = await world.begin()
    with pytest.raises(MailAuthError, match="Google rejected the OAuth client"):
        _ = await world.sign_in.finish(OWNER, state=asked["state"], code="c")


async def test_signing_in_again_updates_the_account(world: _World):
    asked = await world.begin(name="Personal")
    first = await world.sign_in.finish(OWNER, state=asked["state"], code="c")
    world.profile = {"emailAddress": "Ada@Example.org"}
    asked = await world.begin()
    again = await world.sign_in.finish(OWNER, state=asked["state"], code="c")
    assert (again.id, again.name) == (first.id, "Personal")
    assert len(await world.mail.list_accounts(OWNER)) == 1


async def test_a_reconnect_keeps_to_its_own_address(world: _World):
    asked = await world.begin(name="Personal")
    account = await world.sign_in.finish(OWNER, state=asked["state"], code="c")

    asked = await world.begin(account_id=account.id)
    assert (await world.sign_in.finish(OWNER, state=asked["state"], code="c")).id == account.id

    world.profile = {"emailAddress": "someone@example.org"}
    asked = await world.begin(account_id=account.id)
    with pytest.raises(MailError, match="you signed in as someone@example.org"):
        _ = await world.sign_in.finish(OWNER, state=asked["state"], code="c")

    with pytest.raises(MailError, match="not a Microsoft account"):
        _ = await world.begin("microsoft", account_id=account.id)
    asked = await world.begin(account_id=account.id)
    await world.mail.delete_account(OWNER, account.id)
    with pytest.raises(NotFoundError):
        _ = await world.sign_in.finish(OWNER, state=asked["state"], code="c")


async def test_a_taken_name_is_caught_before_the_consent_page(world: _World):
    _ = await world.mail.create_account(
        OWNER, name="ada@example.org", address="ada@example.org", password="pw"
    )
    with pytest.raises(MailConflictError):
        _ = await world.begin(name="ada@example.org")
    # Unnamed, the account takes its address as its name, which can be taken too.
    asked = await world.begin()
    account = await world.sign_in.finish(OWNER, state=asked["state"], code="c")
    assert account.name == "ada@example.org (Google)"


async def test_the_client_routes_never_return_the_secret():
    async with client_app() as (client, _app):
        body: dict[str, JsonValue] = {"service": "google", "origin": ORIGIN}
        early = await client.post("/mail/oauth/start", json=body)
        assert early.status_code == 400 and "client ID and secret" in early.text

        saved = await client.put(
            "/mail/oauth/clients/google", json={"client_id": " cid ", "client_secret": "s3cret"}
        )
        assert json_body(saved)["clientId"] == "cid"
        # A later save without a secret keeps the stored one.
        _ = await client.put("/mail/oauth/clients/google", json={"client_id": "cid-2"})
        listed = await client.get("/mail/oauth/clients")
        rows = {str(obj(row)["service"]): obj(row) for row in json_list(listed)}
        assert (rows["google"]["clientId"], rows["google"]["hasSecret"]) == ("cid-2", True)
        assert rows["microsoft"]["hasSecret"] is False
        assert "s3cret" not in saved.text + listed.text

        started = await client.post("/mail/oauth/start", json=body)
        assert str(json_body(started)["url"]).startswith("https://accounts.google.com/")
        stale = await client.post("/mail/oauth/finish", json={"state": "nope", "code": "c"})
        assert stale.status_code == 400
        for path in ("clients/other", "clients/google"):
            bad = await client.put(f"/mail/oauth/{path}", json={"client_id": ""})
            assert bad.status_code == 422
        unknown = await client.put("/mail/oauth/clients/other", json={"client_id": "x"})
        assert unknown.status_code == 404
