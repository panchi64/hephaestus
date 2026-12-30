"""The two REST adapters (Gmail, Microsoft Graph) against mocked vendor APIs.

Both are exercised through the same seam as IMAP and JMAP, so what these assert is the
vendor-shape → domain-model translation and the few places the vendors are genuinely
different (Gmail's labels-as-folders, Graph's structured body)."""

from __future__ import annotations

import base64
from email import message_from_bytes, policy

import httpx2
import pytest
from pydantic import JsonValue

from plugins.mail.services.errors import (
    MailAuthError,
    MailError,
    MailPermissionError,
    MailUnavailableError,
)
from plugins.mail.services.gmail import GmailTransport
from plugins.mail.services.graph import GraphTransport
from plugins.mail.services.models import (
    ROLE_INBOX,
    ROLE_SENT,
    ROLE_SPAM,
    ROLE_TRASH,
    AccountSpec,
    MailAddress,
    MailLabel,
    OutgoingMail,
)

from ._json import obj, parse_json, s

RAW = (
    b"From: Ada Lovelace <ada@example.org>\r\n"
    b"To: operator@example.com\r\n"
    b"Subject: Engine notes\r\n"
    b"Message-ID: <n1@example.org>\r\n"
    b"\r\n"
    b"The engine weaves algebraic patterns.\r\n"
)


def _spec(provider: str) -> AccountSpec:
    return AccountSpec(
        account_id="a1",
        address="operator@example.com",
        provider=provider,
        auth_kind="oauth",
        config={},
        access_token="access-token",
    )


class _Recorder:
    """Records every request and replies from a path → payload table."""

    def __init__(self, routes: dict[str, JsonValue], *, status: int = 200) -> None:
        self.routes: dict[str, JsonValue] = routes
        self.status: int = status
        self.calls: list[tuple[str, str, JsonValue]] = []

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        body = parse_json(request.content) if request.content else None
        self.calls.append((request.method, request.url.path, body))
        if self.status != 200:
            return httpx2.Response(self.status, json={})
        for suffix, payload in self.routes.items():
            if request.url.path.endswith(suffix):
                return httpx2.Response(200, json=payload)
        return httpx2.Response(200, json={})


def _client(recorder: _Recorder) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(transport=httpx2.MockTransport(recorder.handle))


GMAIL_ROUTES: dict[str, JsonValue] = {
    "/labels": {
        "labels": [
            {"id": "INBOX", "name": "INBOX", "messagesTotal": 4, "messagesUnread": 2},
            {"id": "SENT", "name": "SENT"},
            {"id": "SPAM", "name": "SPAM"},
            {"id": "Label_7", "name": "Receipts", "type": "user"},
            {"id": "Label_8", "name": "Clients/Acme", "type": "user"},
        ]
    },
    "/messages": {"messages": [{"id": "m2"}, {"id": "m1"}]},
    "/messages/m1": {
        "id": "m1",
        "threadId": "t1",
        "labelIds": ["INBOX", "UNREAD", "STARRED", "Label_7", "Label_8"],
        "internalDate": "1786000000000",
        "sizeEstimate": 812,
        "snippet": "The engine weaves",
        "raw": base64.urlsafe_b64encode(RAW).decode(),
    },
    "/messages/m2": {
        "id": "m2",
        "threadId": "t2",
        "labelIds": ["INBOX"],
        "raw": base64.urlsafe_b64encode(RAW).decode(),
    },
}


async def test_gmails_own_labels_are_presented_as_folders():
    folders = {
        f.id: f
        for f in await GmailTransport(
            _spec("gmail"), client=_client(_Recorder(GMAIL_ROUTES))
        ).list_folders()
    }
    assert folders["INBOX"].role == ROLE_INBOX
    assert folders["INBOX"].unread == 2
    assert folders["SENT"].role == ROLE_SENT
    assert folders["SPAM"].role == ROLE_SPAM
    assert "Label_7" not in folders  # the operator's own is a label


async def test_gmail_reads_raw_rfc5322_through_the_shared_parser():
    body = await GmailTransport(_spec("gmail"), client=_client(_Recorder(GMAIL_ROUTES))).fetch(
        "INBOX", "m1"
    )
    assert body.text.strip() == "The engine weaves algebraic patterns."
    assert body.header.sender == MailAddress(address="ada@example.org", name="Ada Lovelace")
    assert body.header.thread_id == "t1"
    # Gmail's own state is authoritative over the RFC headers.
    assert body.header.seen is False  # carries UNREAD
    assert body.header.flagged is True  # carries STARRED
    assert body.header.size_bytes == 812


async def test_gmail_listing_reads_only_what_is_not_known():
    recorder = _Recorder(GMAIL_ROUTES)
    headers = await GmailTransport(_spec("gmail"), client=_client(recorder)).list_messages(
        "INBOX", known={"m1"}
    )
    assert [h.uid for h in headers] == ["m2"]
    assert not any(path.endswith("/messages/m1") for _method, path, _body in recorder.calls)


async def test_gmail_listing_names_the_operators_own_labels():
    """Gmail's own, such as INBOX and UNREAD, are left out."""
    unlabelled, labelled = await GmailTransport(
        _spec("gmail"), client=_client(_Recorder(GMAIL_ROUTES))
    ).list_messages("INBOX")
    assert unlabelled.labels == ()
    assert labelled.labels == (
        MailLabel(id="Label_8", name="Clients/Acme"),
        MailLabel(id="Label_7", name="Receipts"),
    )


async def test_gmail_marks_read_by_removing_the_unread_label():
    recorder = _Recorder(GMAIL_ROUTES)
    await GmailTransport(_spec("gmail"), client=_client(recorder)).flag(
        "INBOX", "m1", seen=True, flagged=False
    )
    _method, path, body = recorder.calls[-1]
    assert path.endswith("/messages/m1/modify")
    assert body == {"addLabelIds": [], "removeLabelIds": ["UNREAD", "STARRED"]}


async def test_gmail_delete_trashes_rather_than_erasing():
    recorder = _Recorder(GMAIL_ROUTES)
    await GmailTransport(_spec("gmail"), client=_client(recorder)).delete("INBOX", "m1")
    assert recorder.calls[-1][1].endswith("/messages/m1/trash")


async def test_gmail_send_posts_a_base64url_rfc5322_message():
    recorder = _Recorder(GMAIL_ROUTES)
    message_id = await GmailTransport(_spec("gmail"), client=_client(recorder)).send(
        OutgoingMail(
            to=(MailAddress(address="ada@example.org"),),
            subject="Re: Engine",
            body="Agreed.",
            in_reply_to="<n1@example.org>",
        )
    )
    _method, path, body = recorder.calls[-1]
    assert path.endswith("/messages/send")
    assert body is not None
    raw = base64.urlsafe_b64decode(s(obj(body)["raw"]))
    assert b"In-Reply-To: <n1@example.org>" in raw
    assert message_id.startswith("<")


async def test_a_rejected_token_is_an_auth_error():
    with pytest.raises(MailAuthError):
        await GmailTransport(_spec("gmail"), client=_client(_Recorder({}, status=401))).probe()


@pytest.mark.parametrize(
    ("reason", "error"),
    [
        ("rateLimitExceeded", MailUnavailableError),
        ("userRateLimitExceeded", MailUnavailableError),
        ("insufficientPermissions", MailPermissionError),
        (None, MailPermissionError),
    ],
)
async def test_gmails_rate_limit_is_not_taken_for_a_refused_sign_in(
    reason: str | None, error: type[MailError]
):
    """Gmail answers both with a 403."""

    def refuse(_request: httpx2.Request) -> httpx2.Response:
        if reason is None:
            return httpx2.Response(403, text="<html>Forbidden</html>")
        return httpx2.Response(403, json={"error": {"code": 403, "errors": [{"reason": reason}]}})

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(refuse))
    with pytest.raises(error):
        await GmailTransport(_spec("gmail"), client=client).probe()


GRAPH_MESSAGE: dict[str, JsonValue] = {
    "id": "g1",
    "conversationId": "c1",
    "internetMessageId": "<g1@example.org>",
    "subject": "Quarterly review",
    "from": {"emailAddress": {"address": "ada@example.org", "name": "Ada"}},
    "toRecipients": [{"emailAddress": {"address": "operator@example.com"}}],
    "ccRecipients": [{"emailAddress": {"address": "cc@example.com"}}],
    "receivedDateTime": "2026-08-13T09:00:00Z",
    "isRead": True,
    "flag": {"flagStatus": "flagged"},
    "hasAttachments": True,
    "bodyPreview": "Please review",
    "body": {
        "contentType": "html",
        "content": "<article><p>Please review the numbers "
        + "before Thursday, and let me know if anything looks wrong.</p></article>",
    },
}

GRAPH_ROUTES: dict[str, JsonValue] = {
    "/mailFolders": {
        "value": [
            {"id": "f1", "displayName": "Posteingang", "totalItemCount": 5, "unreadItemCount": 1},
            {"id": "f2", "displayName": "Gesendete Elemente"},
            {"id": "f3", "displayName": "Gelöschte Elemente"},
            {"id": "f4", "displayName": "Inbox"},
        ]
    },
    "/mailFolders/inbox": {"id": "f1"},
    "/mailFolders/sentitems": {"id": "f2"},
    "/mailFolders/deleteditems": {"id": "f3"},
    "/mailFolders/f1/messages": {"value": [GRAPH_MESSAGE]},
    "/messages/g1": GRAPH_MESSAGE,
}


async def test_graph_folder_roles_do_not_depend_on_the_mailboxs_language():
    folders = {
        f.id: f
        for f in await GraphTransport(
            _spec("graph"), client=_client(_Recorder(GRAPH_ROUTES))
        ).list_folders()
    }
    assert folders["f1"].role == ROLE_INBOX
    assert folders["f1"].unread == 1
    assert folders["f2"].role == ROLE_SENT
    assert folders["f3"].role == ROLE_TRASH
    assert folders["f4"].role == "other"


async def test_graph_lists_nested_folders_and_every_page():
    pages: dict[tuple[str, str | None], dict[str, JsonValue]] = {
        ("mailFolders", None): {
            "value": [{"id": "f1", "displayName": "Inbox", "childFolderCount": 1}],
            "@odata.nextLink": "https://elsewhere.example/v1.0/me/mailFolders?$top=100&$skip=100",
        },
        ("mailFolders", "100"): {"value": [{"id": "f2", "displayName": "Receipts"}]},
        ("mailFolders/f1/childFolders", None): {
            "value": [{"id": "f3", "displayName": "Projects", "childFolderCount": 1}]
        },
        ("mailFolders/f3/childFolders", None): {"value": [{"id": "f4", "displayName": "Engine"}]},
    }
    hosts: set[str] = set()

    def answer(request: httpx2.Request) -> httpx2.Response:
        hosts.add(request.url.host)
        path = request.url.path.split("/me/")[1]
        page = pages.get((path, request.url.params.get("$skip")))
        return httpx2.Response(200 if page else 404, json=page or {})

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(answer))
    folders = await GraphTransport(_spec("graph"), client=client).list_folders()

    assert [f.name for f in folders] == ["Inbox", "Receipts", "Projects", "Engine"]
    assert hosts == {"graph.microsoft.com"}


async def test_graph_headers_map_structured_fields():
    headers = await GraphTransport(
        _spec("graph"), client=_client(_Recorder(GRAPH_ROUTES))
    ).list_messages("f1")
    header = headers[0]
    assert header.uid == "g1"
    assert header.sender == MailAddress(address="ada@example.org", name="Ada")
    assert [a.address for a in header.cc] == ["cc@example.com"]
    assert header.seen is True
    assert header.flagged is True
    assert header.has_attachments is True
    assert header.received_at is not None


async def test_graph_html_body_is_reduced_to_text():
    body = await GraphTransport(_spec("graph"), client=_client(_Recorder(GRAPH_ROUTES))).fetch(
        "f1", "g1"
    )
    assert "review the numbers" in body.text
    assert "<p>" not in body.text
    assert body.html is not None


async def test_graph_flag_patches_only_what_was_asked():
    recorder = _Recorder(GRAPH_ROUTES)
    await GraphTransport(_spec("graph"), client=_client(recorder)).flag("f1", "g1", seen=False)
    method, path, body = recorder.calls[-1]
    assert (method, path.endswith("/messages/g1")) == ("PATCH", True)
    assert body == {"isRead": False}


async def test_graph_sends_a_new_email_as_json():
    recorder = _Recorder(GRAPH_ROUTES)
    _ = await GraphTransport(_spec("graph"), client=_client(recorder)).send(
        OutgoingMail(to=(MailAddress(address="ada@example.org"),), subject="Hello", body="Hi.")
    )
    _method, path, body = recorder.calls[-1]
    assert path.endswith("/sendMail")
    message = obj(obj(body)["message"])
    assert message["subject"] == "Hello"
    assert "internetMessageHeaders" not in message


async def test_graph_sends_a_reply_as_mime_with_its_threading_headers():
    sent: list[httpx2.Request] = []

    def accept(request: httpx2.Request) -> httpx2.Response:
        sent.append(request)
        return httpx2.Response(202)

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(accept))
    _ = await GraphTransport(_spec("graph"), client=client).send(
        OutgoingMail(
            to=(MailAddress(address="ada@example.org"),),
            bcc=(MailAddress(address="hidden@example.org"),),
            subject="Re: Quarterly review",
            body="Looks right — thanks.",
            in_reply_to="<g1@example.org>",
            references=("<root@example.org>",),
        )
    )

    assert sent[0].url.path.endswith("/sendMail")
    assert sent[0].headers["Content-Type"] == "text/plain"
    mime = message_from_bytes(base64.b64decode(sent[0].content), policy=policy.default)
    assert mime["In-Reply-To"] == "<g1@example.org>"
    assert mime["References"] == "<root@example.org> <g1@example.org>"
    assert mime["Bcc"] == "hidden@example.org"
    assert mime.get_content().strip() == "Looks right — thanks."
