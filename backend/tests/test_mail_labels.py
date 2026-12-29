"""Labels at each mail service: what is asked of it, and what must never happen to an email."""

from __future__ import annotations

import re
from collections.abc import Callable
from dataclasses import dataclass
from typing import override
from urllib.parse import parse_qs

import aioimaplib
import httpx2
import pytest
from pydantic import JsonValue

from plugins.mail.services.errors import (
    MailConflictError,
    MailError,
    MailReconnectError,
    MailUnsupportedError,
)
from plugins.mail.services.gmail import GmailTransport
from plugins.mail.services.graph import GraphTransport
from plugins.mail.services.imap import ImapTransport
from plugins.mail.services.jmap import JmapTransport
from plugins.mail.services.models import AccountSpec, MailLabel, MessageState

from ._json import arr, obj, parse_json, s


def _spec(provider: str) -> AccountSpec:
    return AccountSpec(
        account_id="a1",
        address="operator@example.com",
        provider=provider,
        auth_kind="oauth",
        config={
            "session_url": "https://jmap.example.com/session",
            "imap_host": "imap.example.com",
        },
        password="hunter2" if provider in ("imap", "jmap") else None,
        access_token="token" if provider in ("gmail", "graph") else None,
    )


def _client(handle: Callable[[httpx2.Request], httpx2.Response]) -> httpx2.AsyncClient:
    return httpx2.AsyncClient(transport=httpx2.MockTransport(handle))


def _body(request: httpx2.Request) -> dict[str, JsonValue]:
    return obj(parse_json(request.content)) if request.content else {}


# --- Gmail --------------------------------------------------------------------


class _Gmail:
    def __init__(self) -> None:
        self.labels: dict[str, str] = {
            "Label_1": "Clients",
            "Label_2": "Clients/Acme",
            "Label_3": "Taxes",
        }
        self.messages: dict[str, set[str]] = {"m1": {"INBOX", "Label_1", "UNREAD"}, "m2": {"SENT"}}
        self.refuse: str | None = None

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        path, body = request.url.path.split("/users/me/")[1], _body(request)
        kind, _, rest = path.partition("/")
        if path == "labels" and request.method == "GET":
            own = [{"id": k, "name": v, "type": "user"} for k, v in self.labels.items()]
            system = {"id": "INBOX", "name": "INBOX", "type": "system"}
            return httpx2.Response(200, json={"labels": [system, *own]})
        if path == "labels":
            self.labels["Label_9"] = s(body["name"])
            return httpx2.Response(200, json={"id": "Label_9", "name": body["name"]})
        if kind == "labels" and request.method == "PATCH":
            if rest == self.refuse:
                return httpx2.Response(429, json={})
            self.labels[rest] = s(body["name"])
            return httpx2.Response(200, json={"id": rest})
        if kind == "labels":
            del self.labels[rest]
            return httpx2.Response(204)
        uid = rest.removesuffix("/modify")
        if uid not in self.messages:
            return httpx2.Response(404, json={})
        if rest.endswith("/modify"):
            self.messages[uid] |= {s(x) for x in arr(body["addLabelIds"])}
            self.messages[uid] -= {s(x) for x in arr(body["removeLabelIds"])}
        return httpx2.Response(200, json={"id": uid, "labelIds": sorted(self.messages[uid])})


async def test_gmail_renames_the_labels_nested_under_one():
    server = _Gmail()
    labels = GmailTransport(_spec("gmail"), client=_client(server.handle)).labels()
    renamed = await labels.rename(MailLabel("Label_1", "Clients"), "Customers")
    assert server.labels == {
        "Label_1": "Customers",
        "Label_2": "Customers/Acme",
        "Label_3": "Taxes",
    }
    assert renamed["Label_2"] == MailLabel("Label_2", "Customers/Acme")


async def test_a_gmail_rename_that_stopped_partway_is_finished_by_asking_again():
    server = _Gmail()
    labels = GmailTransport(_spec("gmail"), client=_client(server.handle)).labels()
    clients = MailLabel("Label_1", "Clients")
    for refused in ("Label_2", "Label_1"):
        server.refuse = refused
        with pytest.raises(MailError):
            _ = await labels.rename(clients, "Customers")
        assert server.labels["Label_1"] == "Clients"
    server.refuse = None
    _ = await labels.rename(clients, "Customers")
    assert set(server.labels.values()) == {"Customers", "Customers/Acme", "Taxes"}


async def test_a_gmail_rename_that_would_clash_further_down_changes_nothing():
    server = _Gmail()
    server.labels["Label_4"] = "Customers/acme"
    before = dict(server.labels)
    labels = GmailTransport(_spec("gmail"), client=_client(server.handle)).labels()
    with pytest.raises(MailConflictError, match="Customers/Acme"):
        _ = await labels.rename(MailLabel("Label_1", "Clients"), "Customers")
    assert server.labels == before


@pytest.mark.parametrize("aside", ["TRASH", "SPAM"])
async def test_a_gmail_message_set_aside_leaves_its_labels_lists(aside: str):
    server = _Gmail()
    server.messages["m1"] = {"Label_1", aside}
    transport = GmailTransport(_spec("gmail"), client=_client(server.handle))
    assert await transport.check("Label_1", ["m1"]) == {"m1": None}
    assert (await transport.check(aside, ["m1"]))["m1"] is not None


async def test_gmail_creates_applies_and_deletes_a_label():
    server = _Gmail()
    labels = GmailTransport(_spec("gmail"), client=_client(server.handle)).labels()
    made = await labels.create("Receipts")
    assert made == MailLabel("Label_9", "Receipts")
    await labels.apply("INBOX", "m1", add=[made], remove=[MailLabel("Label_1", "Clients")])
    assert server.messages["m1"] == {"INBOX", "UNREAD", "Label_9"}
    await labels.delete(made)
    assert "Label_9" not in server.labels


async def test_gmail_says_what_each_message_is_like_now():
    transport = GmailTransport(_spec("gmail"), client=_client(_Gmail().handle))
    assert await transport.check("INBOX", ["m1", "m2", "deleted"]) == {
        "m1": MessageState(False, False, (MailLabel("Label_1", "Clients"),)),
        "m2": None,  # moved out of the inbox
        "deleted": None,
    }


async def test_an_error_during_a_check_is_not_taken_for_a_deletion():
    def failing(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(500 if "/messages/" in request.url.path else 200, json={})

    with pytest.raises(MailError):
        _ = await GmailTransport(_spec("gmail"), client=_client(failing)).check("INBOX", ["m1"])


# --- Outlook ------------------------------------------------------------------


class _Outlook:
    def __init__(self) -> None:
        self.categories: dict[str, str] = {"c1": "Work", "c2": "O'Brien"}
        self.messages: dict[str, list[str]] = {
            "g1": ["Work"],
            "g2": ["Work", "O'Brien"],
            "g3": [],
        }
        self.folders: dict[str, str] = {}
        self.allowed: bool = True
        self.fail_on: str | None = None
        self.queries: list[str] = []

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        path, body = request.url.path.split("/me/")[1], _body(request)
        if path.startswith("outlook/masterCategories"):
            return self._categories(request.method, path, body)
        if path == "messages" or path.endswith("/messages"):
            return self._listing(request)
        if path in ("mailFolders/deleteditems", "mailFolders/junkemail"):
            return httpx2.Response(200, json={"id": path.removeprefix("mailFolders/")})
        uid = path.removeprefix("messages/")
        if uid not in self.messages:
            return httpx2.Response(404, json={})
        if request.method == "PATCH":
            if uid == self.fail_on:
                return httpx2.Response(503, json={})
            self.messages[uid] = [s(x) for x in arr(body["categories"])]
        return httpx2.Response(200, json=self._message(uid))

    def _message(self, uid: str) -> JsonValue:
        categories = list[JsonValue](self.messages[uid])
        folder = self.folders.get(uid, "inbox-id")
        return {"id": uid, "categories": categories, "parentFolderId": folder}

    def _categories(self, method: str, path: str, body: dict[str, JsonValue]) -> httpx2.Response:
        if not self.allowed:
            return httpx2.Response(403, json={})
        if method == "GET":
            listed = [{"id": k, "displayName": v} for k, v in self.categories.items()]
            return httpx2.Response(200, json={"value": listed})
        if method == "POST":
            self.categories["c9"] = s(body["displayName"])
            return httpx2.Response(201, json={"id": "c9"})
        del self.categories[path.rsplit("/", 1)[1]]
        return httpx2.Response(204)

    def _listing(self, request: httpx2.Request) -> httpx2.Response:
        params = parse_qs(request.url.query.decode())
        query = params.get("$filter", [""])[0]
        start = int(params.get("$skip", ["0"])[0])
        self.queries.append(query)
        found = re.search(r"c eq '((?:[^']|'')*)'", query)
        name = found.group(1).replace("''", "'") if found else None
        value = [
            self._message(uid)
            for uid, categories in self.messages.items()
            if name is None or name in categories
        ]
        page = value[start : start + int(params["$top"][0])]
        return httpx2.Response(200, json={"value": page})


async def test_outlook_renames_a_category_by_moving_its_emails_to_a_new_one():
    server = _Outlook()
    labels = GraphTransport(_spec("graph"), client=_client(server.handle)).labels()
    renamed = await labels.rename(MailLabel("category:Work", "Work"), "Office")
    assert renamed == {"category:Work": MailLabel("category:Office", "Office")}
    assert set(server.categories.values()) == {"O'Brien", "Office"}
    assert server.messages == {"g1": ["Office"], "g2": ["O'Brien", "Office"], "g3": []}


async def test_an_outlook_rename_that_stopped_partway_is_finished_by_asking_again():
    server = _Outlook()
    labels = GraphTransport(_spec("graph"), client=_client(server.handle)).labels()
    server.fail_on = "g2"
    work = MailLabel("category:Work", "Work")
    with pytest.raises(MailError):
        _ = await labels.rename(work, "Office")
    assert "Work" in server.categories.values()
    server.fail_on = None
    _ = await labels.rename(work, "Office")
    assert sorted(server.categories.values()) == ["O'Brien", "Office"]
    assert all("Work" not in categories for categories in server.messages.values())


async def test_deleting_an_outlook_category_takes_it_off_its_emails():
    server = _Outlook()
    labels = GraphTransport(_spec("graph"), client=_client(server.handle)).labels()
    await labels.delete(MailLabel("category:O'Brien", "O'Brien"))
    assert list(server.categories.values()) == ["Work"]
    assert server.messages["g2"] == ["Work"]


async def test_an_outlook_sign_in_without_the_permission_asks_to_reconnect():
    server = _Outlook()
    server.allowed = False
    transport = GraphTransport(_spec("graph"), client=_client(server.handle))
    with pytest.raises(MailReconnectError):
        _ = await transport.labels().all()
    # The categories on an email still show.
    assert (await transport.list_messages("inbox-id"))[0].labels[0].name == "Work"


async def test_outlook_lists_a_category_and_checks_its_emails():
    server = _Outlook()
    transport = GraphTransport(_spec("graph"), client=_client(server.handle))
    listed = await transport.list_messages("category:O'Brien")
    assert [h.uid for h in listed] == ["g2"]
    states = await transport.check("category:O'Brien", ["g1", "g2", "deleted"])
    assert states["g1"] is None and states["deleted"] is None
    assert states["g2"] is not None


async def test_a_deleted_or_junk_outlook_email_is_not_listed_under_its_category():
    server = _Outlook()
    server.messages["g3"] = ["Work"]
    server.folders = {"g1": "deleteditems", "g2": "junkemail"}
    transport = GraphTransport(_spec("graph"), client=_client(server.handle))
    # One at a time, so that the ones left out have to be read past.
    listed = await transport.list_messages("category:Work", limit=1)
    assert [h.uid for h in listed] == ["g3"]
    states = await transport.check("category:Work", ["g1", "g2", "g3"])
    assert [uid for uid, state in states.items() if state is not None] == ["g3"]


async def test_outlook_refuses_to_change_only_a_labels_capitals():
    server = _Outlook()
    labels = GraphTransport(_spec("graph"), client=_client(server.handle)).labels()
    with pytest.raises(MailConflictError, match="same name"):
        _ = await labels.rename(MailLabel("category:Work", "Work"), "work")
    assert sorted(server.categories.values()) == ["O'Brien", "Work"]


# --- JMAP ---------------------------------------------------------------------


@pytest.fixture(autouse=True)
def _allow_outbound(monkeypatch: pytest.MonkeyPatch):
    async def _ok(_url: str) -> None:
        return None

    monkeypatch.setattr("plugins.mail.services.jmap.assert_public_url", _ok)


class _Jmap:
    def __init__(self) -> None:
        self.mailboxes: dict[str, dict[str, JsonValue]] = {
            "in": {"id": "in", "name": "Inbox", "role": "inbox"},
            "ar": {"id": "ar", "name": "Archive", "role": "archive"},
            "cl": {"id": "cl", "name": "Clients", "role": None},
            "ac": {"id": "ac", "name": "Acme", "role": None, "parentId": "cl"},
            "tx": {"id": "tx", "name": "Taxes", "role": None},
        }
        self.emails: dict[str, set[str]] = {"e1": {"in", "tx"}, "e2": {"tx"}, "e3": {"in"}}

    def handle(self, request: httpx2.Request) -> httpx2.Response:
        if request.method == "GET":
            session = {
                "apiUrl": "https://jmap.example.com/api",
                "primaryAccounts": {"urn:ietf:params:jmap:mail": "acct"},
            }
            return httpx2.Response(200, json=session)
        responses: list[JsonValue] = []
        queried: list[str] = []
        for call in arr(_body(request)["methodCalls"]):
            name, args, call_id = arr(call)
            answer, queried = self._answer(s(name), obj(args), queried)
            responses.append([name, answer, call_id])
        return httpx2.Response(200, json={"methodResponses": responses})

    def _answer(
        self, name: str, args: dict[str, JsonValue], queried: list[str]
    ) -> tuple[JsonValue, list[str]]:
        if name == "Mailbox/get":
            return {"list": list(self.mailboxes.values())}, queried
        if name == "Mailbox/set":
            return self._set_mailbox(args), queried
        if name == "Email/query":
            wanted = s(obj(args["filter"])["inMailbox"])
            queried = [uid for uid, inside in self.emails.items() if wanted in inside]
            return {"ids": list[JsonValue](queried)}, queried
        if name == "Email/get":
            asked = [s(x) for x in arr(args["ids"])] if "ids" in args else queried
            found: list[JsonValue] = [
                {"id": uid, "mailboxIds": dict.fromkeys(sorted(self.emails[uid]), True)}
                for uid in asked
                if uid in self.emails
            ]
            missing: list[JsonValue] = [uid for uid in asked if uid not in self.emails]
            return {"list": found, "notFound": missing}, queried
        for uid, patch in obj(args["update"]).items():
            for key, value in obj(patch).items():
                mailbox = key.removeprefix("mailboxIds/")
                (self.emails[uid].add if value else self.emails[uid].discard)(mailbox)
            assert self.emails[uid], "an email must be in at least one mailbox"
        return {}, queried

    def _set_mailbox(self, args: dict[str, JsonValue]) -> JsonValue:
        if "create" in args:
            made = obj(obj(args["create"])["new"])
            self.mailboxes["nw"] = {"id": "nw", "role": None, **made}
            return {"created": {"new": {"id": "nw"}}}
        if "update" in args:
            for mailbox, patch in obj(args["update"]).items():
                self.mailboxes[mailbox] |= obj(patch)
            return {}
        assert args["onDestroyRemoveEmails"] is False
        for mailbox in map(s, arr(args["destroy"])):
            if any(mailbox in inside for inside in self.emails.values()):
                return {"notDestroyed": {mailbox: {"type": "mailboxHasEmail"}}}
            del self.mailboxes[mailbox]
        return {}


def _jmap(server: _Jmap) -> JmapTransport:
    return JmapTransport(_spec("jmap"), client=_client(server.handle))


async def test_jmap_labels_are_the_mailboxes_without_a_role_by_full_name():
    assert await _jmap(_Jmap()).labels().all() == [
        MailLabel("cl", "Clients"),
        MailLabel("ac", "Clients/Acme"),
        MailLabel("tx", "Taxes"),
    ]


async def test_deleting_a_jmap_label_archives_the_emails_that_were_only_in_it():
    server = _Jmap()
    await _jmap(server).labels().delete(MailLabel("tx", "Taxes"))
    assert "tx" not in server.mailboxes
    assert server.emails == {"e1": {"in"}, "e2": {"ar"}, "e3": {"in"}}


async def test_a_jmap_label_with_others_under_it_is_not_emptied_or_deleted():
    server = _Jmap()
    server.emails["e3"] = {"cl"}
    with pytest.raises(MailError, match="nested under it"):
        await _jmap(server).labels().delete(MailLabel("cl", "Clients"))
    assert server.emails["e3"] == {"cl"}


async def test_taking_off_an_emails_last_jmap_label_archives_it():
    server = _Jmap()
    await _jmap(server).labels().apply("tx", "e2", add=[], remove=[MailLabel("tx", "Taxes")])
    assert server.emails["e2"] == {"ar"}


async def test_jmap_nests_a_label_by_its_name():
    server = _Jmap()
    labels = _jmap(server).labels()
    _ = await labels.create("Clients/Globex")
    assert (server.mailboxes["nw"]["parentId"], server.mailboxes["nw"]["name"]) == ("cl", "Globex")
    renamed = await labels.rename(MailLabel("cl", "Clients"), "Customers")
    assert renamed["ac"] == MailLabel("ac", "Customers/Acme")
    assert server.mailboxes["cl"]["name"] == "Customers"


async def test_jmap_says_what_each_message_is_like_now():
    states = await _jmap(_Jmap()).check("in", ["e1", "e2", "deleted"])
    assert states["e1"] == MessageState(False, False, (MailLabel("tx", "Taxes"),))
    assert states["e2"] is None and states["deleted"] is None


# --- Gmail over IMAP ----------------------------------------------------------


@dataclass
class _Response:
    result: str
    lines: list[object]


class _GmailImap:
    """Gmail's IMAP server, as far as labels need it."""

    def __init__(self, *, labelled: bool = True) -> None:
        self.labelled: bool = labelled
        self.commands: list[tuple[str, ...]] = []
        self.refuse: str | None = None
        self.present: bytes = b"1 2"
        self.protocol: None = None

    def has_capability(self, capability: str) -> bool:
        return self.labelled and capability == "X-GM-EXT-1"

    async def wait_hello_from_server(self) -> None:
        return None

    async def login(self, _user: str, _password: str) -> _Response:
        return _Response("OK", [])

    def _did(self, *command: str) -> _Response:
        self.commands.append(command)
        return _Response("NO" if command[0] == self.refuse else "OK", [])

    async def select(self, folder: str) -> _Response:
        return self._did("select", folder)

    async def create(self, name: str) -> _Response:
        return self._did("create", name)

    async def rename(self, old: str, new: str) -> _Response:
        return self._did("rename", old, new)

    async def delete(self, name: str) -> _Response:
        return self._did("delete", name)

    async def list(self, _reference: str, _pattern: str) -> _Response:
        lines: list[object] = [
            b'(\\HasNoChildren) "/" "INBOX"',
            b'(\\All \\HasNoChildren) "/" "[Gmail]/All Mail"',
            b'(\\HasNoChildren) "/" "[Gmail]/Starred"',
            b'(\\HasChildren) "/" "Caf&AOk-"',
            b'(\\HasNoChildren) "/" "Caf&AOk-/Bills"',
            b'(\\HasNoChildren) "/" "Archive"',
        ]
        return _Response("OK", lines)

    async def uid_search(self, criteria: str) -> _Response:
        self.commands.append(("search", criteria))
        return _Response("OK", [b"44" if criteria.startswith("X-GM-MSGID") else self.present])

    async def uid(self, verb: str, *args: str) -> _Response:
        if verb == "store":
            return self._did("store", *args)
        if args[1] == "(X-GM-MSGID)":
            return _Response("OK", [b"1 FETCH (X-GM-MSGID 1278 UID 1)"])
        lines: list[object] = [
            rb"1 FETCH (X-GM-MSGID 1278 UID 1 FLAGS (\Seen) "
            + rb'X-GM-LABELS ("\\Inbox" "UID 7 FLAGS (x)"))',
            rb"2 FETCH (UID 2 FLAGS () X-GM-LABELS ({3}",
            bytearray(b"A b"),
            b"))",
        ]
        return _Response("OK", lines)


@pytest.fixture
def gmail_imap(monkeypatch: pytest.MonkeyPatch) -> _GmailImap:
    server = _GmailImap()

    def factory(**_kwargs: object) -> _GmailImap:
        return server

    monkeypatch.setattr(aioimaplib, "IMAP4_SSL", factory)
    return server


async def test_imap_labels_are_separate_from_gmails_own_folders(gmail_imap: _GmailImap):
    transport = ImapTransport(_spec("imap"))
    assert [label.name for label in await transport.labels().all()] == [
        "Archive",
        "Café",
        "Café/Bills",
    ]
    assert [folder.id for folder in await transport.list_folders()] == [
        "INBOX",
        "[Gmail]/All Mail",
        "[Gmail]/Starred",
    ]
    gmail_imap.labelled = False
    with pytest.raises(MailUnsupportedError):
        _ = await transport.labels().all()


async def test_imap_label_commands_quote_and_encode_names(gmail_imap: _GmailImap):
    labels = ImapTransport(_spec("imap")).labels()
    made = await labels.create('Señor "X"')
    assert made.name == 'Señor "X"'
    renamed = await labels.rename(MailLabel("Caf&AOk-", "Café"), "Food & Drink")
    assert renamed["Caf&AOk-/Bills"].name == "Food & Drink/Bills"
    await labels.apply("INBOX", "1", add=[made], remove=[MailLabel("Caf&AOk-", "Café")])
    await labels.delete(made)
    assert [command for command in gmail_imap.commands if command[0] != "select"] == [
        ("create", r'"Se&APE-or \"X\""'),
        ("rename", '"Caf&AOk-"', '"Food &- Drink"'),
        ("store", "1", "+X-GM-LABELS", r'("Se&APE-or \"X\"")'),
        ("store", "1", "-X-GM-LABELS", '("Caf&AOk-")'),
        ("delete", r'"Se&APE-or \"X\""'),
    ]


async def test_the_open_label_is_taken_off_from_all_mail(gmail_imap: _GmailImap):
    """Gmail leaves the open label out of an email's label list."""
    labels = ImapTransport(_spec("imap")).labels()
    cafe = MailLabel("Caf&AOk-", "Café")
    await labels.apply(cafe.id, "1", add=[], remove=[cafe])
    assert gmail_imap.commands == [
        ("select", '"Caf&AOk-"'),
        ("select", '"[Gmail]/All Mail"'),
        ("search", "X-GM-MSGID 1278"),
        ("store", "44", "-X-GM-LABELS", '("Caf&AOk-")'),
    ]


async def test_a_refused_imap_label_command_is_an_error(gmail_imap: _GmailImap):
    gmail_imap.refuse = "create"
    with pytest.raises(MailError, match="refused to create"):
        _ = await ImapTransport(_spec("imap")).labels().create("Taxes")


async def test_imap_says_what_each_message_is_like_now(gmail_imap: _GmailImap):
    states = await ImapTransport(_spec("imap")).check("INBOX", ["1", "2", "3"])
    assert ("search", "UID 1,2,3 UNDELETED") in gmail_imap.commands
    label = "UID 7 FLAGS (x)"
    assert states == {
        "1": MessageState(True, False, (MailLabel(label, label),), server_id="1278"),
        "2": MessageState(False, False, (MailLabel("A b", "A b"),)),
        "3": None,
    }


async def test_a_server_without_labels_still_reports_read_state(
    gmail_imap: _GmailImap, monkeypatch: pytest.MonkeyPatch
):
    gmail_imap.labelled = False

    class _Plain(_GmailImap):
        @override
        async def uid(self, verb: str, *args: str) -> _Response:
            assert args[1] == "(FLAGS)"
            return _Response("OK", [rb"1 FETCH (UID 1 FLAGS (\Flagged))"])

    server = _Plain(labelled=False)
    server.present = b"1"

    def factory(**_kwargs: object) -> _Plain:
        return server

    monkeypatch.setattr(aioimaplib, "IMAP4_SSL", factory)
    states = await ImapTransport(_spec("imap")).check("INBOX", ["1"])
    assert states == {"1": MessageState(False, True)}
