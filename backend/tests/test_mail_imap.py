"""The IMAP/SMTP adapter, driven against a stub ``aioimaplib`` client.

No live server: the point under test is the wire-response → domain-model translation and
the failure mapping (a refused login is an auth error, a dropped socket is an
unavailability the next call recovers from), all of which are ours.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass, replace
from email.message import EmailMessage
from typing import override

import aioimaplib
import aiosmtplib
import pytest

from plugins.mail.services.errors import MailAuthError, MailError, MailUnavailableError
from plugins.mail.services.gmail_imap import is_label
from plugins.mail.services.imap import ImapTransport
from plugins.mail.services.imap_wire import (
    encode_name,
    fetched,
    first_literal,
    parse_list_line,
    search_uids,
)
from plugins.mail.services.models import (
    ROLE_SENT,
    ROLE_SPAM,
    AccountSpec,
    MailAddress,
    OutgoingMail,
)

RAW = (
    b"From: Ada Lovelace <ada@example.org>\r\n"
    b"To: operator@example.com\r\n"
    b"Subject: Analytical Engine\r\n"
    b"Message-ID: <note-1@example.org>\r\n"
    b"Date: Thu, 13 Aug 2026 09:00:00 +0000\r\n"
    b"\r\n"
    b"The engine weaves algebraic patterns.\r\n"
)


@dataclass
class _Response:
    result: str
    lines: list[object]


class _StubTransport:
    """aioimaplib parks the asyncio transport on the protocol object, and closing it is
    the only thing that actually hands the socket back — LOGOUT does not."""

    def __init__(self) -> None:
        self.closed: bool = False

    def close(self) -> None:
        self.closed = True


@dataclass
class _StubProtocol:
    transport: _StubTransport


class _StubClient:
    """Just enough of ``aioimaplib.IMAP4_SSL`` for the adapter's command surface.

    ``capabilities`` is part of that surface: the adapter asks before issuing MOVE or a
    UID EXPUNGE, because the real client raises rather than answering when the server
    never advertised them. Default to the modern set; a test narrows it to play an older
    server.
    """

    def __init__(
        self, *, login_ok: bool = True, capabilities: Iterable[str] = ("MOVE", "UIDPLUS")
    ) -> None:
        self.login_ok: bool = login_ok
        self.capabilities: set[str] = set(capabilities)
        self.commands: list[tuple[object, ...]] = []
        self.selected: list[str] = []
        self.protocol: _StubProtocol = _StubProtocol(transport=_StubTransport())

    def has_capability(self, capability: str) -> bool:
        return capability in self.capabilities

    async def wait_hello_from_server(self) -> None:
        return None

    async def login(self, user: str, password: str) -> _Response:
        if any(char in user + password for char in "\r\n\0"):
            raise ValueError("command argument contains CR, LF or NUL")
        self.commands.append(("login", user))
        return _Response("OK" if self.login_ok else "NO", [])

    async def xoauth2(self, user: str, token: str) -> _Response:
        self.commands.append(("xoauth2", user, token))
        return _Response("OK" if self.login_ok else "NO", [])

    async def select(self, folder: str) -> _Response:
        self.selected.append(folder)
        return _Response("OK", [])

    async def list(self, _reference: str, _pattern: str) -> _Response:
        return _Response(
            "OK",
            [
                b'(\\HasNoChildren) "/" "INBOX"',
                b'(\\HasNoChildren \\Sent) "/" "[Gmail]/Sent Mail"',
                b'(\\Noselect \\HasChildren) "/" "[Gmail]"',
                b'(\\HasNoChildren) "/" "Junk"',
            ],
        )

    async def uid_search(self, criteria: str) -> _Response:
        self.commands.append(("search", criteria))
        return _Response("OK", [b"1 2 3"])

    async def uid(self, verb: str, *args: str) -> _Response:
        self.commands.append((verb, *args))
        if verb == "fetch":
            return _Response("OK", [b"1 FETCH (FLAGS (\\Seen) RFC822.SIZE 120", RAW, b")"])
        return _Response("OK", [])

    async def expunge(self) -> _Response:
        # The folder-wide form. It permanently destroys every `\Deleted` message in the
        # mailbox, including ones another client staged, so the adapter must never issue
        # it — scoped UID EXPUNGE arrives through `uid` above. Failing loudly here is what
        # keeps a regression from quietly costing the operator someone else's mail.
        raise AssertionError("the adapter issued a folder-wide EXPUNGE")

    async def logout(self) -> _Response:
        self.commands.append(("logout",))
        return _Response("OK", [])


def _spec(auth_kind: str = "password", access_token: str | None = None) -> AccountSpec:
    return AccountSpec(
        account_id="a1",
        address="operator@example.com",
        provider="imap",
        auth_kind=auth_kind,
        config={
            "imap_host": "mail.example.com",
            "imap_port": 993,
            "smtp_host": "mail.example.com",
        },
        password="hunter2",
        access_token=access_token,
    )


class _StubSmtp:
    """The sending half: records what it was opened with, and can refuse to open."""

    def __init__(self, refusal: Exception | None = None) -> None:
        self.refusal: Exception | None = refusal
        self.opened: list[dict[str, object]] = []
        self.sent: list[EmailMessage] = []

    async def __aenter__(self) -> _StubSmtp:
        if self.refusal is not None:
            raise self.refusal
        return self

    async def __aexit__(self, *_exc: object) -> None:
        return None

    async def send_message(self, message: EmailMessage) -> None:
        self.sent.append(message)


def _install(
    monkeypatch: pytest.MonkeyPatch, client: _StubClient, smtp: _StubSmtp | None = None
) -> None:
    sender = smtp or _StubSmtp()

    def factory(**_kwargs: object) -> _StubClient:
        return client

    def smtp_factory(**kwargs: object) -> _StubSmtp:
        sender.opened.append(kwargs)
        return sender

    monkeypatch.setattr(aioimaplib, "IMAP4_SSL", factory)
    monkeypatch.setattr(aiosmtplib, "SMTP", smtp_factory)


async def test_probe_logs_in_to_both_servers_and_sends_nothing(monkeypatch: pytest.MonkeyPatch):
    client, smtp = _StubClient(), _StubSmtp()
    _install(monkeypatch, client, smtp)
    await ImapTransport(_spec()).probe()
    assert client.commands[0] == ("login", "operator@example.com")
    [opened] = smtp.opened
    assert (opened["port"], opened["use_tls"], opened["start_tls"]) == (587, False, True)
    assert smtp.sent == []


@pytest.mark.parametrize(
    ("refusal", "error"),
    [
        (aiosmtplib.SMTPAuthenticationError(535, "no"), MailAuthError),
        (aiosmtplib.SMTPConnectError("refused"), MailUnavailableError),
        (OSError("unreachable"), MailUnavailableError),
    ],
)
async def test_a_probe_says_when_only_sending_fails(
    monkeypatch: pytest.MonkeyPatch, refusal: Exception, error: type[MailError]
):
    _install(monkeypatch, _StubClient(), _StubSmtp(refusal))
    with pytest.raises(error, match=r"receiving works, but the sending \(SMTP\) server"):
        await ImapTransport(_spec()).probe()


async def test_a_send_uses_the_accounts_smtp_settings(monkeypatch: pytest.MonkeyPatch):
    smtp = _StubSmtp()
    _install(monkeypatch, _StubClient(), smtp)
    spec = _spec()
    spec = replace(spec, config={**spec.config, "smtp_port": 465, "smtp_ssl": True})
    message_id = await ImapTransport(spec).send(
        OutgoingMail(to=(MailAddress(address="ada@example.org"),), subject="Hi", body="Hello")
    )
    [opened] = smtp.opened
    assert (opened["port"], opened["use_tls"], opened["start_tls"]) == (465, True, None)
    assert [m["Message-ID"] for m in smtp.sent] == [message_id]


async def test_an_oauth_account_authenticates_with_xoauth2(monkeypatch: pytest.MonkeyPatch):
    client = _StubClient()
    _install(monkeypatch, client)
    await ImapTransport(_spec(auth_kind="oauth", access_token="ya29.token")).probe()
    assert client.commands[0] == ("xoauth2", "operator@example.com", "ya29.token")


async def test_a_refused_login_is_an_auth_error(monkeypatch: pytest.MonkeyPatch):
    client = _StubClient(login_ok=False)
    _install(monkeypatch, client)
    with pytest.raises(MailAuthError):
        await ImapTransport(_spec()).probe()
    # A connection that is never returned is holding a socket no one else can reach: the
    # handle lives only inside `_connect`, and the sync loop retries every few minutes.
    assert client.protocol.transport.closed is True


async def test_a_password_with_a_line_break_is_an_auth_error(monkeypatch: pytest.MonkeyPatch):
    client = _StubClient()
    _install(monkeypatch, client)
    spec = replace(_spec(), password="hunter2\r\nA1 LOGOUT")
    with pytest.raises(MailAuthError):
        await ImapTransport(spec).probe()
    assert client.protocol.transport.closed is True


async def test_an_unreachable_server_is_an_availability_error(monkeypatch: pytest.MonkeyPatch):
    class _Dead(_StubClient):
        @override
        async def wait_hello_from_server(self) -> None:
            raise OSError("connection refused")

    client = _Dead()
    _install(monkeypatch, client)
    with pytest.raises(MailUnavailableError):
        await ImapTransport(_spec()).probe()
    assert client.protocol.transport.closed is True


async def test_a_dropped_connection_is_retried_on_the_next_call(monkeypatch: pytest.MonkeyPatch):
    class _Flaky(_StubClient):
        def __init__(self) -> None:
            super().__init__()
            self.fail_next_search: bool = True

        @override
        async def uid_search(self, criteria: str) -> _Response:
            if self.fail_next_search:
                self.fail_next_search = False
                raise TimeoutError
            return await super().uid_search(criteria)

    client = _Flaky()
    _install(monkeypatch, client)
    transport = ImapTransport(_spec())
    assert client.protocol.transport.closed is False  # control: nothing has closed it yet
    with pytest.raises(MailUnavailableError):
        _ = await transport.list_messages("INBOX")
    # Dropped means released, not just forgotten. Servers time idle IMAP sessions out
    # routinely, and a client left behind holds its socket and TLS session for as long as
    # the process runs — one leak per drop, with nothing to bound it.
    assert client.protocol.transport.closed is True
    # The failed command dropped the cached connection, so this one logs in afresh.
    assert await transport.list_messages("INBOX")
    assert [c for c in client.commands if c[0] == "login"]


async def test_a_command_timeout_drops_the_connection(monkeypatch: pytest.MonkeyPatch):
    class _Stalled(_StubClient):
        @override
        async def uid(self, verb: str, *args: str) -> _Response:
            if verb == "fetch":
                raise aioimaplib.CommandTimeout(aioimaplib.Command("FETCH", "A1"))
            return await super().uid(verb, *args)

    client = _Stalled()
    _install(monkeypatch, client)
    transport = ImapTransport(_spec())
    with pytest.raises(MailUnavailableError):
        _ = await transport.fetch("INBOX", "1")
    assert client.protocol.transport.closed is True


async def test_close_logs_out_and_then_releases_the_socket(monkeypatch: pytest.MonkeyPatch):
    """LOGOUT is a courtesy to the server, not a release on this side — aioimaplib leaves
    the transport open either way, so the socket is closed explicitly after it."""
    client = _StubClient()
    _install(monkeypatch, client)
    transport = ImapTransport(_spec())
    await transport.probe()
    await transport.close()
    assert client.commands[-1] == ("logout",)
    assert client.protocol.transport.closed is True


async def test_folders_carry_special_use_and_name_derived_roles(monkeypatch: pytest.MonkeyPatch):
    _install(monkeypatch, _StubClient())
    folders = {f.id: f for f in await ImapTransport(_spec()).list_folders()}
    assert set(folders) == {"INBOX", "[Gmail]/Sent Mail", "Junk"}
    assert folders["[Gmail]/Sent Mail"].role == ROLE_SENT
    assert folders["[Gmail]/Sent Mail"].name == "Sent Mail"
    assert folders["Junk"].role == ROLE_SPAM  # no special-use flag — matched by name


async def test_listing_maps_wire_responses_to_headers(monkeypatch: pytest.MonkeyPatch):
    _install(monkeypatch, _StubClient())
    headers = await ImapTransport(_spec()).list_messages("INBOX", limit=2)
    assert [h.uid for h in headers] == ["3", "2"]
    assert headers[0].sender.address == "ada@example.org"
    assert headers[0].sender.name == "Ada Lovelace"
    assert headers[0].subject == "Analytical Engine"
    assert headers[0].seen is True
    assert "algebraic patterns" in headers[0].snippet


EMAIL_ID = b"3 FETCH (X-GM-MSGID 1278455344230334865 "


class _GmailClient(_StubClient):
    """Gmail's IMAP server, answering a fetch with ``response``."""

    def __init__(self, response: list[object]) -> None:
        super().__init__(capabilities=("MOVE", "UIDPLUS", "X-GM-EXT-1"))
        self.response: list[object] = response

    @override
    async def uid(self, verb: str, *args: str) -> _Response:
        self.commands.append((verb, *args))
        return _Response("OK", self.response)


async def _labels_listed(
    monkeypatch: pytest.MonkeyPatch, response: list[object], folder: str = "INBOX"
) -> tuple[str, ...]:
    client = _GmailClient(response)
    _install(monkeypatch, client)
    [header] = await ImapTransport(_spec()).list_messages(folder, limit=1)
    items = "(X-GM-MSGID X-GM-LABELS FLAGS RFC822.SIZE BODY.PEEK[])"
    assert ("fetch", "3", items) in client.commands
    assert header.server_id == "1278455344230334865"
    assert (header.subject, header.seen) == ("Analytical Engine", True)
    return tuple(label.name for label in header.labels)


async def test_gmail_over_imap_names_the_operators_own_labels(monkeypatch: pytest.MonkeyPatch):
    labels = rb'("\\Inbox" "\\Important" Taxes "Clients/Acme (old)" "Caf&AOk-" "Say \"hi\"")'
    line = EMAIL_ID + b"X-GM-LABELS " + labels + rb" UID 3 FLAGS (\Seen) BODY[] {230}"
    assert await _labels_listed(monkeypatch, [line, bytearray(RAW), b")"]) == (
        "Café",
        "Clients/Acme (old)",
        'Say "hi"',
        "Taxes",
    )


async def test_the_open_labels_own_name_is_added(monkeypatch: pytest.MonkeyPatch):
    """Gmail doesn't list the label whose mailbox is open."""
    line = EMAIL_ID + rb"X-GM-LABELS (Taxes) UID 3 FLAGS (\Seen) BODY[] {230}"
    listed = await _labels_listed(monkeypatch, [line, bytearray(RAW), b")"], folder="Caf&AOk-")
    assert listed == ("Café", "Taxes")


async def test_a_folder_with_a_space_in_its_name_is_quoted(monkeypatch: pytest.MonkeyPatch):
    client = _StubClient()
    _install(monkeypatch, client)
    transport = ImapTransport(_spec())
    _ = await transport.list_messages("[Gmail]/Sent Mail")
    await transport.move("[Gmail]/Sent Mail", "1", 'Say "hi"')
    assert client.selected == ['"[Gmail]/Sent Mail"']
    assert ("move", "1", r'"Say \"hi\""') in client.commands


async def test_a_label_sent_as_a_literal_is_read(monkeypatch: pytest.MonkeyPatch):
    response: list[object] = [
        EMAIL_ID + b"X-GM-LABELS (Taxes {9}",
        bytearray(b"Odd (one)"),
        rb' "\\Sent") UID 3 FLAGS (\Seen) BODY[] {230}',
        bytearray(RAW),
        b")",
    ]
    assert await _labels_listed(monkeypatch, response) == ("Odd (one)", "Taxes")


async def test_a_sender_cannot_write_labels_into_the_message(monkeypatch: pytest.MonkeyPatch):
    forged = RAW + b"X-GM-LABELS (Trusted)\r\n"
    line = EMAIL_ID + rb"UID 3 FLAGS (\Seen) BODY[] {250}"
    assert await _labels_listed(monkeypatch, [line, bytearray(forged), b")"]) == ()


@pytest.mark.parametrize(
    ("encoded", "name"),
    [("Plain", "Plain"), ("R&-D", "R&D"), ("&ZeVnLIqe-", "日本語"), ("bad &!!-", "bad &!!-")],
)
def test_folder_names_are_decoded(encoded: str, name: str):
    folder = parse_list_line(f'(\\HasNoChildren) "/" "{encoded}"')
    assert folder is not None
    assert (folder.id, folder.name) == (encoded, name)
    if name != encoded or name.isalpha():
        assert encode_name(name) == encoded


@pytest.mark.parametrize(
    ("known", "limit", "read"),
    [
        ({"1", "2"}, 50, ["3"]),
        ({"3"}, 50, ["2", "1"]),
        ({"3"}, 2, ["2"]),
        ({"1", "2", "3"}, 50, []),
    ],
)
async def test_a_listing_reads_what_is_not_known_of_the_newest_page(
    monkeypatch: pytest.MonkeyPatch, known: set[str], limit: int, read: list[str]
):
    """Older messages too: they move up into the page as others leave the folder."""
    client = _StubClient()
    _install(monkeypatch, client)
    headers = await ImapTransport(_spec()).list_messages("INBOX", limit=limit, known=known)
    assert [h.uid for h in headers] == read
    assert [c[1] for c in client.commands if c[0] == "fetch"] == read


def test_a_label_with_an_unbalanced_bracket_does_not_hide_the_next_reply():
    lines: list[object] = [
        rb'1 FETCH (UID 1 FLAGS () X-GM-LABELS ("Todo :)"))',
        rb"* 2 FETCH (UID 2 FLAGS (\Seen) X-GM-LABELS ())",
    ]
    assert {uid: flags for uid, (_text, flags) in fetched(lines).items()} == {
        "1": set(),
        "2": {"\\seen"},
    }


@pytest.mark.parametrize("root", ["[Gmail]", "[Google Mail]", "[GoogleMail]"])
def test_gmails_own_folders_are_not_labels_in_any_country(root: str):
    folder = parse_list_line(f'(\\HasNoChildren) "/" "{root}/Starred"', by_name=False)
    assert folder is not None
    assert not is_label(folder)


async def test_listings_hide_messages_flagged_deleted(monkeypatch: pytest.MonkeyPatch):
    """A `\\Deleted` message is gone to every mail client, and on a server without UIDPLUS
    that flag is all a delete leaves behind — listing it would resurrect it."""
    client = _StubClient()
    _install(monkeypatch, client)
    _ = await ImapTransport(_spec()).list_messages("INBOX")
    assert ("search", "UNDELETED") in client.commands


async def test_fetch_returns_a_parsed_body(monkeypatch: pytest.MonkeyPatch):
    _install(monkeypatch, _StubClient())
    body = await ImapTransport(_spec()).fetch("INBOX", "1")
    assert body.text.strip() == "The engine weaves algebraic patterns."
    assert body.header.message_id == "<note-1@example.org>"


async def test_flag_writes_only_the_requested_flags(monkeypatch: pytest.MonkeyPatch):
    client = _StubClient()
    _install(monkeypatch, client)
    await ImapTransport(_spec()).flag("INBOX", "1", seen=True)
    stores = [c for c in client.commands if c[0] == "store"]
    assert stores == [("store", "1", "+FLAGS", "(\\Seen)")]


async def test_move_falls_back_to_copy_when_the_server_refuses_move(
    monkeypatch: pytest.MonkeyPatch,
):
    class _NoMove(_StubClient):
        @override
        async def uid(self, verb: str, *args: str) -> _Response:
            if verb == "move":
                self.commands.append((verb, *args))
                return _Response("NO", [])
            return await super().uid(verb, *args)

    client = _NoMove()
    _install(monkeypatch, client)
    await ImapTransport(_spec()).move("INBOX", "1", "Archive")
    assert [c[0] for c in client.commands][-3:] == ["copy", "store", "expunge"]
    assert client.commands[-1] == ("expunge", "1")  # scoped to the message just copied


async def test_move_skips_straight_to_the_fallback_when_move_is_unadvertised(
    monkeypatch: pytest.MonkeyPatch,
):
    """aioimaplib raises instead of answering when MOVE was never advertised, so the
    capability has to be read before issuing — otherwise the fallback is unreachable on
    exactly the servers that need it, and the move surfaces as a dropped connection."""
    client = _StubClient(capabilities=("UIDPLUS",))
    _install(monkeypatch, client)
    await ImapTransport(_spec()).move("INBOX", "1", "Archive")
    verbs = [c[0] for c in client.commands]
    assert "move" not in verbs
    assert verbs[-3:] == ["copy", "store", "expunge"]


async def test_delete_expunges_only_the_message_it_was_given(monkeypatch: pytest.MonkeyPatch):
    client = _StubClient()
    _install(monkeypatch, client)
    await ImapTransport(_spec()).delete("INBOX", "2")
    assert client.commands[-2:] == [
        ("store", "2", "+FLAGS", "(\\Deleted)"),
        ("expunge", "2"),  # UID EXPUNGE (RFC 4315), not the folder-wide form
    ]
    # And the form it replaced, kept executable: `delete` used to end in a bare
    # `client.expunge()`. Reintroducing it here or in the move fallback trips the stub.
    with pytest.raises(AssertionError, match="folder-wide EXPUNGE"):
        _ = await client.expunge()


async def test_delete_without_uidplus_leaves_the_message_flagged(monkeypatch: pytest.MonkeyPatch):
    """No UIDPLUS means no way to narrow an expunge, so nothing is expunged: the message
    is left flagged `\\Deleted`, which is recoverable and hidden from listings. Reaping it
    would take every other client's pending deletion in the folder with it."""
    client = _StubClient(capabilities=("MOVE",))
    _install(monkeypatch, client)
    await ImapTransport(_spec()).delete("INBOX", "2")
    assert [c[0] for c in client.commands] == ["login", "store"]
    assert client.commands[-1] == ("store", "2", "+FLAGS", "(\\Deleted)")


class _GmailFolders(_StubClient):
    """Gmail with a Trash named in the account's language, or none shown over IMAP."""

    def __init__(self, *, trash: bool = True, takes_moves: bool = True) -> None:
        super().__init__(capabilities=("MOVE", "UIDPLUS", "X-GM-EXT-1"))
        self.trash: bool = trash
        self.takes_moves: bool = takes_moves

    @override
    async def list(self, _reference: str, _pattern: str) -> _Response:
        lines: list[object] = [b'(\\HasNoChildren) "/" "INBOX"']
        if self.trash:
            lines.append(b'(\\HasNoChildren \\Trash) "/" "[Gmail]/Papelera"')
        return _Response("OK", lines)

    @override
    async def uid(self, verb: str, *args: str) -> _Response:
        self.commands.append((verb, *args))
        return _Response("OK" if verb != "move" or self.takes_moves else "NO", [])


@pytest.mark.parametrize("folder", ["INBOX", "Taxes"])
async def test_a_gmail_delete_moves_the_message_to_trash(
    monkeypatch: pytest.MonkeyPatch, folder: str
):
    """Expunging from a Gmail folder only takes that label off, so the email would stay in
    All Mail and under its other labels."""
    client = _GmailFolders()
    _install(monkeypatch, client)
    await ImapTransport(_spec()).delete(folder, "2")
    assert client.selected == [f'"{folder}"']
    assert client.commands[1:] == [("move", "2", '"[Gmail]/Papelera"')]


async def test_a_gmail_delete_from_trash_expunges(monkeypatch: pytest.MonkeyPatch):
    client = _GmailFolders()
    _install(monkeypatch, client)
    await ImapTransport(_spec()).delete("[Gmail]/Papelera", "2")
    assert [c[0] for c in client.commands[1:]] == ["store", "expunge"]


@pytest.mark.parametrize(
    ("client", "message"),
    [
        (_GmailFolders(trash=False), "Show in IMAP"),
        (_GmailFolders(takes_moves=False), "refused to move"),
    ],
)
async def test_a_gmail_delete_that_cannot_reach_trash_fails(
    monkeypatch: pytest.MonkeyPatch, client: _GmailFolders, message: str
):
    _install(monkeypatch, client)
    with pytest.raises(MailError, match=message):
        await ImapTransport(_spec()).delete("INBOX", "2")
    assert not {"store", "expunge"} & {c[0] for c in client.commands}


async def test_a_missing_folder_is_a_domain_error(monkeypatch: pytest.MonkeyPatch):
    class _NoFolder(_StubClient):
        @override
        async def select(self, folder: str) -> _Response:
            return _Response("NO", [])

    _install(monkeypatch, _NoFolder())
    with pytest.raises(MailError):
        _ = await ImapTransport(_spec()).fetch("Nope", "1")


def test_response_parsing_helpers():
    assert search_uids([b"* SEARCH", b"4 5 6"]) == ["4", "5", "6"]
    assert search_uids([b"* SEARCH"]) == []
    assert first_literal([b"1 FETCH (", RAW, b")"]) == RAW
    assert first_literal([b")"]) is None
    assert parse_list_line(b'(\\Noselect) "/" "[Gmail]"') is None
