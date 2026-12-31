"""IMAP + SMTP — the universal baseline transport.

Reading is ``aioimaplib`` (asyncio IMAP4rev1, including IDLE so a mailbox pushes rather
than being polled); sending is ``aiosmtplib``. Both are pure-Python asyncio clients over
the stdlib's TLS, so this adapter carries no platform-specific facility (`XC-PORT-1`).

Connections are **opened lazily and held**: IMAP login is expensive (TLS handshake +
auth), and the sync loop comes back to the same mailbox repeatedly. Every command
re-establishes the connection if it dropped, so a server that times the session out
recovers on the next call instead of failing it.

An OAuth account authenticates with ``XOAUTH2`` using the access token the service opened
and refreshed; a password account uses ``LOGIN``. Either way, the secret arrives as a
value on the :class:`~plugins.mail.services.models.AccountSpec` — this adapter never touches the
vault or the database.
"""

from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncGenerator, AsyncIterator, Awaitable, Collection, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import replace
from typing import override

import aioimaplib
import aiosmtplib

from .errors import MailAuthError, MailError, MailUnavailableError
from .gmail_imap import (
    EMAIL_ID_ITEM,
    GMAIL_CAPABILITY,
    LABELS_ITEM,
    GmailImapLabels,
    email_id_in,
    is_label,
    labels_in,
    without,
)
from .imap_wire import fetched, first_literal, flags_of, parse_list_line, quote, search_uids
from .models import (
    ROLE_TRASH,
    AccountSpec,
    MailAddress,
    MailBody,
    MailFolder,
    MailHeader,
    MessageState,
    OutgoingMail,
    TransportCapabilities,
)
from .parse import build_outgoing, parse_message
from .transport import LabelStore, MailTransport, WatchableTransport

logger = logging.getLogger(__name__)

_CONNECT_TIMEOUT_S = 20.0
# How long an IDLE wait is held before it is renewed. RFC 2177 requires a re-issue at
# least every 29 minutes; servers are stricter in practice, so renew well inside that.
_IDLE_RENEW_S = 240.0


class ImapTransport(MailTransport, WatchableTransport):
    """A :class:`~plugins.mail.services.transport.MailTransport` over IMAP (read) + SMTP (send)."""

    def __init__(self, spec: AccountSpec) -> None:
        self._spec: AccountSpec = spec
        self._client: aioimaplib.IMAP4_SSL | None = None
        self._selected: str | None = None
        # One command at a time: an IMAP connection is a single command stream, and the
        # sync loop, the routes and the agent's tools all share this one transport.
        self._lock: asyncio.Lock = asyncio.Lock()

    # --- seam ---------------------------------------------------------------

    @override
    def capabilities(self) -> TransportCapabilities:
        return TransportCapabilities(idle=True, search=True, move=True, flags=True, threads=False)

    @override
    async def probe(self) -> None:
        async with self._lock:
            _ = await self._connect()
        if not self._spec.password:
            return
        try:
            async with self._smtp():
                pass
        except aiosmtplib.SMTPAuthenticationError as exc:
            raise MailAuthError(
                "receiving works, but the sending (SMTP) server rejected this account's credentials"
            ) from exc
        except (aiosmtplib.SMTPException, OSError) as exc:
            raise MailUnavailableError(
                f"receiving works, but the sending (SMTP) server could not be reached: {exc}"
            ) from exc

    @override
    async def list_folders(self) -> list[MailFolder]:
        async with self._session() as client:
            status, lines = await self._command(client.list('""', "*"))
            if status != "OK":
                raise MailError("the server refused to list this account's folders")
            labelled = client.has_capability(GMAIL_CAPABILITY)
            found = [parse_list_line(line, by_name=not labelled) for line in lines]
            folders = [folder for folder in found if folder is not None]
            return [f for f in folders if not is_label(f)] if labelled else folders

    @override
    def labels(self) -> LabelStore:
        return GmailImapLabels(self._session, self._select, self._search, self._command)

    @override
    async def list_messages(
        self, folder: str, *, limit: int = 50, known: Collection[str] = ()
    ) -> list[MailHeader]:
        async with self._session() as client:
            # `UNDELETED`: without UIDPLUS, a delete leaves only a flag (see `_expunge`). The
            # whole folder, since older messages move up into the page as others leave it.
            newest = (await self._search(client, folder, "UNDELETED"))[-limit:][::-1]
            return [await self._fetch_header(client, uid) for uid in newest if uid not in known]

    @override
    async def check(self, folder: str, uids: Sequence[str]) -> dict[str, MessageState | None]:
        if not uids:
            return {}
        async with self._session() as client:
            there = await self._search(client, folder, f"UID {','.join(uids)} UNDELETED")
            states: dict[str, MessageState | None] = {uid: None for uid in uids if uid not in there}
            if not there:
                return states
            labelled = client.has_capability(GMAIL_CAPABILITY)
            items = f"({EMAIL_ID_ITEM} FLAGS {LABELS_ITEM})" if labelled else "(FLAGS)"
            status, lines = await self._command(client.uid("fetch", ",".join(there), items))
            if status != "OK":
                raise MailError(f"the server refused to read {folder!r}")
            for uid, (text, flags) in fetched(lines).items():
                if uid in there:
                    states[uid] = MessageState(
                        seen="\\seen" in flags,
                        flagged="\\flagged" in flags,
                        labels=labels_in(text, folder) if labelled else (),
                        server_id=email_id_in(text) if labelled else None,
                    )
            return states

    @override
    async def fetch(self, folder: str, uid: str) -> MailBody:
        async with self._lock:
            client = await self._connect()
            await self._select(client, folder)
            status, lines = await self._command(client.uid("fetch", uid, "(BODY.PEEK[])"))
            raw = first_literal(lines)
            if status != "OK" or raw is None:
                raise MailError("that message is no longer on the server")
            return parse_message(raw, uid=uid)

    @override
    async def send(self, message: OutgoingMail) -> str:
        sender = _self_address(self._spec)
        composed = build_outgoing(sender, message)
        try:
            async with self._smtp() as client:
                _ = await client.send_message(composed)
        except aiosmtplib.SMTPAuthenticationError as exc:
            raise MailAuthError("the mail server rejected this account's credentials") from exc
        except (aiosmtplib.SMTPException, OSError) as exc:
            raise MailUnavailableError(f"the message could not be sent: {exc}") from exc
        return str(composed.get("Message-ID"))

    @override
    async def flag(
        self, folder: str, uid: str, *, seen: bool | None = None, flagged: bool | None = None
    ) -> None:
        changes = [(seen, "\\Seen"), (flagged, "\\Flagged")]
        async with self._lock:
            client = await self._connect()
            await self._select(client, folder)
            for wanted, flag in changes:
                if wanted is None:
                    continue
                verb = "+FLAGS" if wanted else "-FLAGS"
                _ = await self._command(client.uid("store", uid, verb, f"({flag})"))

    @override
    async def move(self, folder: str, uid: str, destination: str) -> None:
        async with self._lock:
            client = await self._connect()
            await self._select(client, folder)
            if await self._moved(client, uid, destination):
                return
            # Pre-RFC 6851 servers have no MOVE: copy, then flag the original deleted.
            _ = await self._command(client.uid("copy", uid, quote(destination)))
            _ = await self._command(client.uid("store", uid, "+FLAGS", "(\\Deleted)"))
            await self._expunge(client, uid)

    @override
    async def delete(self, folder: str, uid: str) -> None:
        async with self._lock:
            client = await self._connect()
            if client.has_capability(GMAIL_CAPABILITY):
                trash = await self._gmail_trash(client)
                if folder != trash:
                    # Expunging an email from a Gmail folder only takes that label off it.
                    # Trash takes it out of all of them.
                    await self._select(client, folder)
                    if not await self._moved(client, uid, trash):
                        raise MailError("Gmail refused to move that message to its Trash")
                    return
            await self._select(client, folder)
            _ = await self._command(client.uid("store", uid, "+FLAGS", "(\\Deleted)"))
            await self._expunge(client, uid)

    async def _gmail_trash(self, client: aioimaplib.IMAP4_SSL) -> str:
        """Gmail's Trash, whose name follows the account's language."""
        status, lines = await self._command(client.list('""', "*"))
        found = [parse_list_line(line, by_name=False) for line in lines] if status == "OK" else []
        trash = next((f.id for f in found if f is not None and f.role == ROLE_TRASH), None)
        if trash is None:
            raise MailError(
                'turn on "Show in IMAP" for Trash in Gmail\'s label settings to delete email here'
            )
        return trash

    @override
    async def close(self) -> None:
        client, self._client, self._selected = self._client, None, None
        if client is None:
            return
        with suppress(Exception):
            _ = await asyncio.wait_for(client.logout(), timeout=5.0)
        # aioimaplib leaves the socket open after a LOGOUT.
        _drop_socket(client)

    # --- push (IMAP IDLE) ------------------------------------------------------

    @override
    async def watch(self, folder: str) -> AsyncIterator[None]:
        """Yield once per server-side change in ``folder`` (RFC 2177 IDLE), renewing the
        idle well inside the protocol's 29-minute ceiling. The caller stops by breaking
        out of the iteration; the connection is left open for ordinary commands."""
        while True:
            async with self._lock:
                client = await self._connect()
                await self._select(client, folder)
                idle = await client.idle_start(timeout=_IDLE_RENEW_S)
                try:
                    _ = await client.wait_server_push()
                finally:
                    client.idle_done()
                    with suppress(asyncio.TimeoutError):
                        _ = await asyncio.wait_for(idle, timeout=5.0)
            yield None

    # --- internals -------------------------------------------------------------

    @asynccontextmanager
    async def _session(self) -> AsyncGenerator[aioimaplib.IMAP4_SSL]:
        """The connection, held for as long as a run of commands needs it."""
        async with self._lock:
            yield await self._connect()

    async def _search(self, client: aioimaplib.IMAP4_SSL, folder: str, criteria: str) -> list[str]:
        await self._select(client, folder)
        status, lines = await self._command(client.uid_search(criteria))
        if status != "OK":
            raise MailError(f"the server refused to search {folder!r}")
        return search_uids(lines)

    def _username(self) -> str:
        return str(self._spec.config.get("username") or self._spec.address)

    def _smtp(self) -> aiosmtplib.SMTP:
        """A sending connection, which logs in on entry."""
        config = self._spec.config
        ssl = bool(config.get("smtp_ssl", False))
        return aiosmtplib.SMTP(
            hostname=str(config.get("smtp_host") or config.get("imap_host") or ""),
            port=_int_setting(config.get("smtp_port"), 587),
            username=self._username(),
            password=self._spec.password,
            use_tls=ssl,
            start_tls=None if ssl else True,
            timeout=_CONNECT_TIMEOUT_S,
        )

    async def _connect(self) -> aioimaplib.IMAP4_SSL:
        if self._client is not None:
            return self._client
        config = self._spec.config
        host = str(config.get("imap_host") or "")
        if not host:
            raise MailError("this account has no IMAP server configured")
        client = aioimaplib.IMAP4_SSL(
            host=host, port=_int_setting(config.get("imap_port"), 993), timeout=_CONNECT_TIMEOUT_S
        )
        try:
            await client.wait_hello_from_server()
            if self._spec.access_token:
                status, _lines = await self._command(
                    client.xoauth2(self._username(), self._spec.access_token)
                )
            else:
                status, _lines = await self._command(
                    client.login(self._username(), self._spec.password or "")
                )
            if status != "OK":
                raise MailAuthError("the mail server rejected this account's credentials")
        except (TimeoutError, OSError) as exc:
            # aioimaplib opens the socket in its constructor, and only this frame has it.
            _drop_socket(client)
            raise MailUnavailableError(f"could not reach the mail server: {exc}") from exc
        except ValueError as exc:
            # aioimaplib refuses a command argument holding CR, LF or NUL.
            _drop_socket(client)
            raise MailAuthError(
                "this account's username or credentials contain a line break or NUL byte"
            ) from exc
        except Exception:
            _drop_socket(client)  # a refused login, or a domain error out of `_command`
            raise
        self._client = client
        self._selected = None
        return client

    async def _select(self, client: aioimaplib.IMAP4_SSL, folder: str) -> None:
        if self._selected == folder:
            return
        status, _lines = await self._command(client.select(quote(folder)))
        if status != "OK":
            raise MailError(f"no such folder: {folder!r}")
        self._selected = folder

    async def _moved(self, client: aioimaplib.IMAP4_SSL, uid: str, destination: str) -> bool:
        """Whether the server took a UID MOVE (RFC 6851). The capability is checked first
        because aioimaplib raises when MOVE isn't advertised, rather than answering."""
        if not client.has_capability("MOVE"):
            return False
        status, _lines = await self._command(client.uid("move", uid, quote(destination)))
        return status == "OK"

    async def _expunge(self, client: aioimaplib.IMAP4_SSL, uid: str) -> None:
        """Reap one ``\\Deleted``-flagged message, never the whole mailbox.

        A bare ``EXPUNGE`` also destroys what other clients have flagged and not committed.
        ``UID EXPUNGE`` (RFC 4315) takes one message, but needs UIDPLUS; without it the message
        stays flagged, and listings hide it.
        """
        if not client.has_capability("UIDPLUS"):
            logger.debug("no UIDPLUS: leaving uid %s flagged \\Deleted rather than expunging", uid)
            return
        _ = await self._command(client.uid("expunge", uid))

    async def _command(self, awaitable: Awaitable[aioimaplib.Response]) -> tuple[str, list[object]]:
        """Await one IMAP command, turning connection-level failures into domain errors
        and dropping the cached connection so the next call reconnects."""
        try:
            response = await awaitable
        # `uid` and `fetch` time out through aioimaplib's own per-command timer, which raises
        # `CommandTimeout` rather than `TimeoutError`.
        except (TimeoutError, OSError, aioimaplib.Abort, aioimaplib.CommandTimeout) as exc:
            # Forgetting the client would leak its socket. No LOGOUT as in `close`: the
            # caller would wait on a dead connection.
            client, self._client, self._selected = self._client, None, None
            _drop_socket(client)
            raise MailUnavailableError(f"the mail server connection failed: {exc}") from exc
        return response.result, list(response.lines)

    async def _fetch_header(self, client: aioimaplib.IMAP4_SSL, uid: str) -> MailHeader:
        """One listing entry. ``BODY.PEEK[]`` (rather than a HEADER-only fetch) is used
        so the snippet is real body text; IMAP has no snippet of its own, and a second
        round trip per message to build one would cost more than the fetch."""
        items = ["FLAGS", "RFC822.SIZE", "BODY.PEEK[]"]
        labelled = client.has_capability(GMAIL_CAPABILITY)
        if labelled:
            items = [EMAIL_ID_ITEM, LABELS_ITEM, *items]
        status, lines = await self._command(client.uid("fetch", uid, f"({' '.join(items)})"))
        raw = first_literal(lines)
        if status != "OK" or raw is None:
            raise MailError(f"message {uid} could not be read")
        text = without(lines, raw)
        flags = flags_of(text)
        return replace(
            parse_message(raw, uid=uid).header,
            seen="\\seen" in flags,
            flagged="\\flagged" in flags,
            labels=labels_in(text, self._selected or "") if labelled else (),
            server_id=email_id_in(text) if labelled else None,
        )


def _drop_socket(client: aioimaplib.IMAP4_SSL | None) -> None:
    """Give the connection's socket back to the OS. Never raises, so that the failure that
    prompted it is the one reported."""
    if client is None:
        return
    with suppress(Exception):
        protocol = client.protocol
        if protocol is not None and protocol.transport is not None:
            protocol.transport.close()


def _self_address(spec: AccountSpec) -> MailAddress:
    display = str(spec.config.get("display_name") or "")
    return MailAddress(address=spec.address, name=display or None)


def _int_setting(value: object, default: int) -> int:
    """A port-like account setting, falling back to ``default`` when it is unset or empty."""
    return int(value) if value and isinstance(value, str | int | float) else default
