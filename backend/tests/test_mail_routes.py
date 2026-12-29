"""The `/mail` surface: what the Email screen reads and writes, and how a
provider failure is reported rather than leaked."""

from __future__ import annotations

from dataclasses import replace
from typing import override

import httpx2
import pytest
from fastapi import FastAPI
from pydantic import JsonValue

from plugins.mail.services import MailService
from plugins.mail.services.errors import MailAuthError
from plugins.mail.services.models import MailBody, MailFolder, MailLabel
from plugins.mail.services.service import AccountView
from routes.deps import app_state

from ._helpers import client_app
from ._json import json_body, json_list, obj, parse_json, s
from .mail_fakes import FakeTransport, install_transport, sample_header


async def _connected(
    app: FastAPI, *, subject: str = "Quarterly report", text: str = "The report is attached.\n"
) -> tuple[AccountView, FakeTransport]:
    """An account with a fake transport already wired, so nothing touches a network."""
    mail = app_state(app).services.get(MailService)
    account = await mail.create_account(
        "operator", name="Personal", address="operator@example.com", password="hunter2"
    )
    transport = FakeTransport()
    transport.messages["INBOX"] = [
        MailBody(header=replace(sample_header("1"), subject=subject), text=text)
    ]
    await install_transport(mail, "operator", account.id, transport)
    return account, transport


async def _boot(client: httpx2.AsyncClient) -> None:
    """Force the lazily-built mail service onto ``app.state`` the way a request does."""
    _ = await client.get("/mail/accounts")


async def _only_message(client: httpx2.AsyncClient, account_id: str) -> dict[str, JsonValue]:
    [listed] = json_list(await client.get(f"/mail/messages?account_id={account_id}"))
    return obj(listed)


async def test_accounts_round_trip_without_ever_returning_the_secret():
    async with client_app() as (client, _app):
        created = await client.post(
            "/mail/accounts",
            json={
                "name": "Personal",
                "address": "operator@example.com",
                "password": "hunter2",
            },
        )
        assert created.status_code == 201
        body = json_body(created)
        assert body["address"] == "operator@example.com"
        assert body["status"] == "untested"
        assert "hunter2" not in created.text
        assert "secret" not in body and "password" not in body

        listed = json_list(await client.get("/mail/accounts"))
        assert [obj(a)["id"] for a in listed] == [body["id"]]

        assert (await client.delete(f"/mail/accounts/{body['id']}")).status_code == 204
        assert json_list(await client.get("/mail/accounts")) == []


async def test_an_account_needs_an_address():
    async with client_app() as (client, _app):
        resp = await client.post("/mail/accounts", json={"address": "   "})
        assert resp.status_code == 422


async def test_two_accounts_cannot_share_a_name():
    async with client_app() as (client, _app):
        first = {"name": "Work", "address": "a@example.com"}
        assert (await client.post("/mail/accounts", json=first)).status_code == 201
        clash = await client.post("/mail/accounts", json={**first, "address": "b@example.com"})
        assert clash.status_code == 409
        assert "Work" in clash.text

        other = json_body(
            await client.post("/mail/accounts", json={"name": "Home", "address": "b@example.com"})
        )
        renamed = await client.patch(f"/mail/accounts/{other['id']}", json={"name": "Work"})
        assert renamed.status_code == 409


async def test_an_edit_form_can_start_from_the_accounts_settings():
    async with client_app() as (client, _app):
        config: dict[str, JsonValue] = {"imap_host": "mail.example.com", "imap_port": 993}
        created = await client.post(
            "/mail/accounts",
            json={"address": "operator@example.com", "config": config, "password": "hunter2"},
        )
        assert json_body(created)["config"] == config
        [listed] = json_list(await client.get("/mail/accounts"))
        assert obj(listed)["config"] == config


async def test_moving_an_account_to_another_mailbox_drops_its_cached_mail():
    async with client_app() as (client, app):
        await _boot(client)
        account, transport = await _connected(app)
        _ = await _only_message(client, account.id)
        mail = app_state(app).services.get(MailService)

        same = await client.patch(
            f"/mail/accounts/{account.id}", json={"name": "Renamed", "address": account.address}
        )
        assert same.status_code == 200
        assert len(await mail.cache.list_messages("operator", account_id=account.id)) == 1

        moved = await client.patch(
            f"/mail/accounts/{account.id}", json={"address": "other@example.com"}
        )
        assert json_body(moved)["address"] == "other@example.com"
        assert await mail.cache.list_messages("operator", account_id=account.id) == []
        assert transport.closed


async def test_a_failed_sync_marks_the_account_until_one_works():
    class _Expired(FakeTransport):
        expired: bool = True

        @override
        async def list_folders(self) -> list[MailFolder]:
            if self.expired:
                raise MailAuthError("this account's authorization has expired")
            return await super().list_folders()

    async with client_app() as (client, app):
        await _boot(client)
        account, _transport = await _connected(app)
        mail = app_state(app).services.get(MailService)
        transport = _Expired()
        await install_transport(mail, "operator", account.id, transport)

        with pytest.raises(MailAuthError):
            await mail.pull("operator", account.id, None)
        [failing] = json_list(await client.get("/mail/accounts"))
        assert obj(failing)["status"] == "error"
        assert "expired" in s(obj(failing)["errorDetail"])

        transport.expired = False
        await mail.pull("operator", account.id, None)
        [working] = json_list(await client.get("/mail/accounts"))
        assert (obj(working)["status"], obj(working)["errorDetail"]) == ("ok", None)


async def test_a_missing_account_is_a_404_not_a_crash():
    async with client_app() as (client, _app):
        assert (await client.get("/mail/accounts/nope/folders")).status_code == 404
        assert (await client.post("/mail/accounts/nope/probe")).status_code == 404
        assert (await client.delete("/mail/accounts/nope")).status_code == 404


async def test_the_listing_carries_the_triage_the_backend_decided():
    """Urgency, tags, spam and the summary are backend verdicts — the screen renders
    them, it never derives them."""
    async with client_app() as (client, app):
        await _boot(client)
        account, _transport = await _connected(app)
        resp = await client.get(f"/mail/messages?account_id={account.id}")
        assert resp.status_code == 200
        [row] = json_list(resp)
        message = obj(row)

    assert message["accountId"] == account.id
    assert message["folderId"] == "INBOX"
    assert message["from"] == "ada@example.org"
    assert message["subject"] == "Quarterly report"
    assert message["body"] == ""  # a listing carries no body
    assert set(message) >= {"urgency", "tags", "spam", "summary", "read", "flagged"}


async def test_the_operators_labels_come_before_the_categories_and_are_not_repeated():
    async with client_app() as (client, app):
        await _boot(client)
        account, transport = await _connected(app)
        labels = (MailLabel("L1", "Clients/Acme"), MailLabel("L2", "Work"))
        header = replace(sample_header("1"), labels=labels)
        transport.messages["INBOX"] = [MailBody(header=header, text="hello")]
        listed = await _only_message(client, account.id)
        mail = app_state(app).services.get(MailService)
        await mail.cache.apply_triage(
            s(listed["id"]), summary="", urgency="normal", tags=["work", "contract"], spam=False
        )
        assert (await _only_message(client, account.id))["tags"] == [
            "Clients/Acme",
            "Work",
            "contract",
        ]


async def test_reading_a_message_returns_the_body_split_from_its_quoted_history():
    """`EMAIL-4` — the reading pane can show the sender's own prose without the thread."""
    async with client_app() as (client, app):
        await _boot(client)
        account, _transport = await _connected(
            app,
            text="Sounds good.\n\nOn Mon, Ada wrote:\n> the original question\n",
        )
        listed = await _only_message(client, account.id)
        read = json_body(await client.get(f"/mail/messages/{listed['id']}"))

    assert "Sounds good." in s(read["body"])
    assert s(read["replyText"]).strip() == "Sounds good."
    assert read["quotedText"] is not None
    assert "the original question" in s(read["quotedText"])


async def test_marking_read_writes_through_to_the_provider():
    async with client_app() as (client, app):
        await _boot(client)
        account, transport = await _connected(app)
        listed = await _only_message(client, account.id)
        assert listed["read"] is False

        resp = await client.patch(f"/mail/messages/{listed['id']}", json={"read": True})
        assert resp.status_code == 204
        assert transport.flagged == [("INBOX", "1", True, None)]

        again = await _only_message(client, account.id)
        assert again["read"] is True


async def test_sending_needs_a_recipient():
    async with client_app() as (client, app):
        await _boot(client)
        account, _transport = await _connected(app)
        resp = await client.post(
            "/mail/send", json={"account_id": account.id, "to": [], "subject": "hi"}
        )
        assert resp.status_code == 422


async def test_the_operator_can_send_without_an_approval_gate():
    """Pressing SEND in your own client *is* the consent — the gate is on the agent's
    tool, not here."""
    async with client_app() as (client, app):
        await _boot(client)
        account, transport = await _connected(app)
        resp = await client.post(
            "/mail/send",
            json={
                "account_id": account.id,
                "to": ["ada@example.org"],
                "subject": "Re: report",
                "body": "On its way.",
            },
        )
        assert resp.status_code == 200
        assert json_body(resp)["messageId"]

    [sent] = transport.sent
    assert [a.address for a in sent.to] == ["ada@example.org"]
    assert sent.body == "On its way."


async def test_a_reply_threads_the_original():
    async with client_app() as (client, app):
        await _boot(client)
        account, transport = await _connected(app)
        listed = await _only_message(client, account.id)
        resp = await client.post(
            f"/mail/messages/{listed['id']}/reply", json={"body": "Understood."}
        )
        assert resp.status_code == 200

    [sent] = transport.sent
    assert sent.subject.startswith("Re: ")
    assert [a.address for a in sent.to] == ["ada@example.org"]


async def test_a_reply_can_be_sent_after_its_email_left_the_folder():
    async with client_app() as (client, app):
        await _boot(client)
        account, transport = await _connected(app)
        listed = await _only_message(client, account.id)
        transport.messages["INBOX"] = []  # archived on a phone while the reply was written
        refreshed = f"/mail/messages?account_id={account.id}&refresh=true"
        assert json_list(await client.get(refreshed)) == []
        resp = await client.post(
            "/mail/send",
            json={
                "account_id": account.id,
                "to": [listed["from"]],
                "subject": "Re: Quarterly report",
                "body": "Understood.",
                "in_reply_to": listed["messageId"],
            },
        )
        assert resp.status_code == 200

    [sent] = transport.sent
    assert sent.in_reply_to == "<1@example.org>"


async def test_a_missing_message_is_a_404_on_every_message_endpoint():
    async with client_app() as (client, app):
        await _boot(client)
        _ = await _connected(app)
        assert (await client.get("/mail/messages/nope")).status_code == 404
        assert (await client.patch("/mail/messages/nope", json={"read": True})).status_code == 404
        assert (await client.delete("/mail/messages/nope")).status_code == 404
        assert (
            await client.post("/mail/messages/nope/reply", json={"body": "x"})
        ).status_code == 404


class _Refused(FakeTransport):
    @override
    async def list_folders(self) -> list[MailFolder]:
        raise MailAuthError("the password was rejected")


async def test_rejected_mail_credentials_dont_answer_like_an_ended_sign_in():
    """The app signs the operator out on any 401 or 423."""
    async with client_app() as (client, app):
        await _boot(client)
        account, _transport = await _connected(app)
        await install_transport(
            app_state(app).services.get(MailService), "operator", account.id, _Refused()
        )
        resp = await client.get(f"/mail/accounts/{account.id}/folders")

    assert resp.status_code == 502
    assert json_body(resp)["detail"] == "the password was rejected"


async def test_folders_report_their_normalized_role():
    """So the screen can find Sent without telling IMAP flags from Gmail label ids."""
    async with client_app() as (client, app):
        await _boot(client)
        account, _transport = await _connected(app)
        folders = [
            obj(f) for f in json_list(await client.get(f"/mail/accounts/{account.id}/folders"))
        ]

    assert [f["id"] for f in folders]
    inbox = next(f for f in folders if f["role"] == "inbox")
    assert inbox["accountId"] == account.id
    assert isinstance(inbox["count"], int)


async def test_the_style_profile_is_absent_until_one_exists_then_operator_editable():
    """`EMAIL-3` — the operator's own words outrank ours, which is what `edited` records."""
    async with client_app() as (client, _app):
        await _boot(client)
        assert parse_json((await client.get("/mail/style-profile")).content) is None

        saved = await client.put("/mail/style-profile", json={"profile": "Terse. No filler."})
        assert saved.status_code == 200
        assert json_body(saved) == {
            "profile": "Terse. No filler.",
            "sampleCount": 0,
            "edited": True,
        }
        assert json_body(await client.get("/mail/style-profile"))["edited"] is True


async def test_an_empty_style_profile_is_refused():
    async with client_app() as (client, _app):
        await _boot(client)
        assert (await client.put("/mail/style-profile", json={"profile": ""})).status_code == 422


async def test_suggestions_degrade_to_none_with_no_utility_model_bound():
    """A workspace with nothing to generate from returns an empty list, not a 500."""
    async with client_app() as (client, app):
        await _boot(client)
        account, _transport = await _connected(app)
        listed = await _only_message(client, account.id)
        resp = await client.get(f"/mail/messages/{listed['id']}/suggestions")

    assert resp.status_code == 200
    assert json_list(resp) == []
