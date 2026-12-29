"""Managing labels through the API, against the sample mailbox: what changes here follows what
the mail service accepted."""

from __future__ import annotations

import json
from collections.abc import AsyncGenerator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import override

import httpx2
import pytest

from devkit.seed.mail import mailbox
from plugins.mail.services import (
    MailConflictError,
    MailError,
    MailReconnectError,
    MailService,
)
from plugins.mail.services.fixture import MAILBOX_KEY, FixtureTransport
from plugins.mail.services.labels import MailLabels
from plugins.mail.services.models import AccountSpec, MailLabel
from plugins.mail.services.transport import LabelStore
from plugins.mail.services.unfinished_renames import UnfinishedRenames
from routes.deps import app_state

from ._helpers import client_app
from ._json import arr, json_body, json_list, obj, parse_json, s
from .mail_fakes import FakeTransport, install_transport


class _Mailbox:
    def __init__(self, client: httpx2.AsyncClient, account_id: str, path: Path) -> None:
        self.client: httpx2.AsyncClient = client
        self.account_id: str = account_id
        self.path: Path = path
        self.labels_url: str = f"/mail/accounts/{account_id}/labels"

    async def names(self) -> list[str]:
        listed = json_body(await self.client.get(self.labels_url))
        return [s(obj(label)["name"]) for label in arr(listed["labels"])]

    async def by_sender(self, folder: str = "INBOX", *, refresh: bool = False) -> dict[str, str]:
        params = {"account_id": self.account_id, "folder": folder, "refresh": refresh}
        rows = json_list(await self.client.get("/mail/messages", params=params))
        return {s(obj(row)["fromName"]): s(obj(row)["id"]) for row in rows}

    async def labels_on(self, sender: str) -> list[str]:
        message = await self.client.get(f"/mail/messages/{(await self.by_sender())[sender]}")
        return [s(obj(label)["name"]) for label in arr(json_body(message)["labels"])]


@asynccontextmanager
async def _open(tmp_path: Path, store: LabelStore | None = None) -> AsyncGenerator[_Mailbox]:
    """An account on the sample mailbox, or with ``store`` for its labels."""
    path = tmp_path / "mailbox.json"
    _ = path.write_text(mailbox(datetime(2026, 11, 25, 12, tzinfo=UTC)))
    async with client_app() as (client, app):
        _ = await client.get("/mail/accounts")
        mail = app_state(app).services.get(MailService)
        account = await mail.create_account(
            "operator", name="Northwind", address="alex@northwind.example", password="x"
        )
        spec = AccountSpec(
            account.id, account.address, "fixture", "password", config={MAILBOX_KEY: str(path)}
        )
        transport: object = FixtureTransport(spec)
        if store is not None:
            transport = FakeTransport()
            transport.label_store = store
        await install_transport(mail, "operator", account.id, transport)
        yield _Mailbox(client, account.id, path)


async def test_a_label_is_created_applied_and_listed(tmp_path: Path):
    async with _open(tmp_path) as box:
        made = await box.client.post(box.labels_url, json={"name": "  To file  "})
        assert (made.status_code, json_body(made)["name"]) == (201, "To file")
        assert "To file" in await box.names()

        label_id = json_body(made)["id"]
        sam = (await box.by_sender())["Sam Ortega"]
        changed = await box.client.patch(
            f"/mail/messages/{sam}/labels", json={"add": [label_id], "remove": ["Friends"]}
        )
        assert changed.status_code == 204
        assert await box.labels_on("Sam Ortega") == ["To file"]
        # The email is older than others already listed, and is found under its new label.
        assert list(await box.by_sender("To file")) == ["Sam Ortega"]


async def test_renaming_a_label_follows_it_onto_the_emails(tmp_path: Path):
    async with _open(tmp_path) as box:
        _ = await box.by_sender("Brightline")
        renamed = await box.client.patch(
            box.labels_url, params={"label_id": "Brightline"}, json={"name": "Brightline/2027"}
        )
        assert renamed.status_code == 400  # nested under itself
        renamed = await box.client.patch(
            box.labels_url, params={"label_id": "Brightline"}, json={"name": "Accounts/Bright"}
        )
        assert json_body(renamed) == {
            "Brightline": {"id": "Accounts/Bright", "name": "Accounts/Bright"}
        }
        assert "Accounts/Bright" in await box.labels_on("Dana Whitfield")
        assert list(await box.by_sender("Accounts/Bright")) == ["Dana Whitfield"]


async def test_a_rename_reports_the_labels_nested_under_it(tmp_path: Path):
    async with _open(tmp_path) as box:
        _ = await box.client.post(box.labels_url, json={"name": "Clients"})
        renamed = json_body(
            await box.client.patch(
                box.labels_url, params={"label_id": "Clients"}, json={"name": "Customers"}
            )
        )
        assert obj(renamed["Clients/Renewals"])["id"] == "Customers/Renewals"


async def test_deleting_a_label_keeps_its_emails(tmp_path: Path):
    async with _open(tmp_path) as box:
        before = await box.by_sender()
        deleted = await box.client.delete(box.labels_url, params={"label_id": "Clients/Renewals"})
        assert deleted.status_code == 204
        assert "Clients/Renewals" not in await box.names()
        assert await box.labels_on("Dana Whitfield") == ["Brightline", "Needs signature"]
        assert await box.by_sender() == before


async def test_a_label_added_elsewhere_arrives_on_a_refresh(tmp_path: Path):
    async with _open(tmp_path) as box:
        assert await box.labels_on("Priya Nair") == []
        document = obj(parse_json(box.path.read_bytes()))
        obj(arr(document["messages"])[0])["labels"] = ["Design"]
        _ = box.path.write_text(json.dumps(document))
        _ = await box.by_sender(refresh=True)
        assert await box.labels_on("Priya Nair") == ["Design"]


@pytest.mark.parametrize(
    ("name", "status"),
    [
        ("hosting", 409),  # taken, whatever its case
        ("Sent", 409),  # a folder
        ("   ", 400),
        ("two\nlines", 400),
        ("Clients//Acme", 400),
        ("\\Inbox", 400),
        ("x" * 226, 400),
    ],
)
async def test_a_name_that_cannot_be_used_is_refused(tmp_path: Path, name: str, status: int):
    async with _open(tmp_path) as box:
        before = await box.names()
        assert (await box.client.post(box.labels_url, json={"name": name})).status_code == status
        assert await box.names() == before


async def test_only_a_listed_label_can_be_changed(tmp_path: Path):
    async with _open(tmp_path) as box:
        for label_id in ("INBOX", "../accounts"):
            gone = await box.client.delete(box.labels_url, params={"label_id": label_id})
            assert gone.status_code == 404
        sam = (await box.by_sender())["Sam Ortega"]
        added = await box.client.patch(f"/mail/messages/{sam}/labels", json={"add": ["INBOX"]})
        assert added.status_code == 404


class _Store(LabelStore):
    """One label, at a service that refuses to change it."""

    @override
    async def all(self) -> list[MailLabel]:
        return [MailLabel("L1", "Taxes")]

    @override
    async def create(self, name: str) -> MailLabel:
        raise MailError("the service refused")

    @override
    async def rename(self, label: MailLabel, name: str) -> dict[str, MailLabel]:
        raise MailError("the service refused")

    @override
    async def delete(self, label: MailLabel) -> None:
        raise MailError("the service refused")

    @override
    async def apply(
        self, folder: str, uid: str, *, add: Sequence[MailLabel], remove: Sequence[MailLabel]
    ) -> None:
        raise MailError("the service refused")


async def test_a_refused_change_changes_nothing_here(tmp_path: Path):
    async with _open(tmp_path, _Store()) as box:
        [message, *_rest] = (await box.by_sender()).values()
        refused = await box.client.patch(f"/mail/messages/{message}/labels", json={"add": ["L1"]})
        assert refused.status_code == 400
        assert "the service refused" in refused.text
        opened = json_body(await box.client.get(f"/mail/messages/{message}"))
        assert opened["labels"] == []


class _NewLabelForARename(_Store):
    """Renames as Outlook does, by making a new label. Its first try stops after that."""

    def __init__(self) -> None:
        self.names: list[str] = ["Taxes"]
        self.stops: bool = True

    @override
    async def all(self) -> list[MailLabel]:
        return [MailLabel(name, name) for name in self.names]

    @override
    async def rename(self, label: MailLabel, name: str) -> dict[str, MailLabel]:
        if name not in self.names:
            self.names.append(name)
        if self.stops:
            self.stops = False
            raise MailError("the connection was lost")
        self.names.remove(label.name)
        return {label.id: MailLabel(name, name)}


async def test_a_rename_that_stopped_partway_is_finished_after_a_restart():
    store = _NewLabelForARename()
    async with client_app() as (client, app):
        _ = await client.get("/mail/accounts")
        mail = app_state(app).services.get(MailService)
        account = await mail.create_account("operator", name="P", address="a@b.c", password="x")
        transport = FakeTransport()
        transport.label_store = store
        await install_transport(mail, "operator", account.id, transport)
        state = app_state(app)

        def labels() -> MailLabels:
            """As a restart leaves it: made anew over the same database."""
            return MailLabels(mail, UnfinishedRenames(state.db_engine, state.vault))

        with pytest.raises(MailError, match="connection was lost"):
            _ = await labels().rename("operator", account.id, "Taxes", "Tax")
        assert store.names == ["Taxes", "Tax"]
        # Another label still can't take a name that is in use.
        store.names.append("Old")
        with pytest.raises(MailConflictError):
            _ = await labels().rename("operator", account.id, "Old", "Tax")

        renamed = await labels().rename("operator", account.id, "Taxes", "Tax")
        assert renamed == {"Taxes": MailLabel("Tax", "Tax")}
        assert store.names == ["Tax", "Old"]


async def test_an_account_without_labels_says_so(tmp_path: Path):
    async with _open(tmp_path) as box:
        listed = json_body(await box.client.get(box.labels_url))
        assert (listed["supported"], listed["blocked"]) == (True, None)

    async with client_app() as (client, app):
        _ = await client.get("/mail/accounts")
        mail = app_state(app).services.get(MailService)
        account = await mail.create_account("operator", name="P", address="a@b.c", password="x")
        await install_transport(mail, "operator", account.id, FakeTransport())
        url = f"/mail/accounts/{account.id}/labels"
        assert json_body(await client.get(url)) == {
            "labels": [],
            "supported": False,
            "blocked": None,
        }
        assert (await client.post(url, json={"name": "Taxes"})).status_code == 409


async def test_a_sign_in_that_does_not_cover_labels_leaves_the_account_working(tmp_path: Path):
    class _Uncovered(_Store):
        @override
        async def all(self) -> list[MailLabel]:
            raise MailReconnectError("reconnect this account to manage its labels")

    async with _open(tmp_path, _Uncovered()) as box:
        listed = json_body(await box.client.get(box.labels_url))
        assert listed["blocked"] == "reconnect this account to manage its labels"
        assert (await box.client.post(box.labels_url, json={"name": "X"})).status_code == 409
        _ = await box.by_sender()
        [account] = json_list(await box.client.get("/mail/accounts"))
        assert obj(account)["status"] == "ok"
