"""Gmail over its REST API.

Gmail's model is labels, not folders: a message carries a set of label ids and "moving"
it means swapping one label for another. Gmail's own (the inbox, sent, trash) are presented
as folders and the operator's as labels (:mod:`plugins.mail.services.gmail_labels`); either
kind's id lists its messages.

Reading uses ``format=RAW``: Gmail hands back the original RFC 5322 bytes, so the message
goes through the same :mod:`plugins.mail.services.parse` layer as an IMAP fetch. One parser for
every provider, and the quoted/signature split (`EMAIL-4`) behaves identically.
"""

from __future__ import annotations

import base64
from collections.abc import Collection, Mapping, Sequence
from dataclasses import replace
from datetime import UTC, datetime
from typing import override

import httpx2

from core.concurrency import gather_bounded
from services.shapes import as_int, as_list, as_str, dict_list

from .errors import MailError, MailGoneError
from .gmail_labels import GmailLabels
from .models import (
    ROLE_ARCHIVE,
    ROLE_DRAFTS,
    ROLE_INBOX,
    ROLE_OTHER,
    ROLE_SENT,
    ROLE_SPAM,
    ROLE_TRASH,
    AccountSpec,
    MailAddress,
    MailBody,
    MailFolder,
    MailHeader,
    MailLabel,
    MessageState,
    OutgoingMail,
    TransportCapabilities,
    by_name,
)
from .parse import build_outgoing, parse_message, snippet_of
from .rest import RestApi
from .transport import LabelStore, MailTransport

_BASE_URL = "https://gmail.googleapis.com/gmail/v1/users/me"

# How many per-message reads a listing keeps in flight. Gmail's per-user rate limit is
# generous but real, and this is one operator's mailbox, not a crawler: enough to collapse
# a page's round trips into a handful, low enough not to look like a burst.
_LIST_CONCURRENCY = 8

# Gmail's system label ids → our normalized roles.
_ROLES = {
    "INBOX": ROLE_INBOX,
    "SENT": ROLE_SENT,
    "DRAFT": ROLE_DRAFTS,
    "TRASH": ROLE_TRASH,
    "SPAM": ROLE_SPAM,
    "CATEGORY_PERSONAL": ROLE_OTHER,
}


class GmailTransport(MailTransport):
    """A :class:`~plugins.mail.services.transport.MailTransport` over the Gmail REST API."""

    def __init__(self, spec: AccountSpec, *, client: httpx2.AsyncClient | None = None) -> None:
        self._spec: AccountSpec = spec
        self._api: RestApi = RestApi(spec, _BASE_URL, client=client)
        self._labels: GmailLabels = GmailLabels(self._api)

    @override
    def capabilities(self) -> TransportCapabilities:
        return TransportCapabilities(idle=False, search=True, move=True, flags=True, threads=True)

    @override
    async def probe(self) -> None:
        _ = await self._api.request("GET", "profile")

    async def address(self) -> str | None:
        """The mailbox's own address, which a sign-in doesn't otherwise reveal."""
        return as_str((await self._api.request("GET", "profile")).get("emailAddress"))

    @override
    async def list_folders(self) -> list[MailFolder]:
        payload = await self._api.request("GET", "labels")
        folders: list[MailFolder] = []
        for label in dict_list(payload.get("labels")):
            if label.get("type") == "user":
                continue
            label_id = str(label["id"])
            folders.append(
                MailFolder(
                    id=label_id,
                    name=str(label.get("name") or label_id),
                    role=_ROLES.get(label_id, ROLE_ARCHIVE if label_id == "ALL" else ROLE_OTHER),
                    total=as_int(label.get("messagesTotal")),
                    unread=as_int(label.get("messagesUnread")),
                )
            )
        return folders

    @override
    def labels(self) -> LabelStore:
        return self._labels

    @override
    async def list_messages(
        self, folder: str, *, limit: int = 50, known: Collection[str] = ()
    ) -> list[MailHeader]:
        params = {"labelIds": folder, "maxResults": str(limit)}
        listing = await self._api.request("GET", "messages", params=params)
        listed = [str(stub["id"]) for stub in dict_list(listing.get("messages"))]
        wanted = [message_id for message_id in listed if message_id not in known]
        if not wanted:
            return []
        labels = await self._labels_by_id()
        # The listing holds ids only, so each header is a request of its own, sent several
        # at a time: one by one, a page is fifty round trips.
        bodies = await gather_bounded(
            [self._read(message_id, labels) for message_id in wanted], _LIST_CONCURRENCY
        )
        return [body.header for body in bodies]

    @override
    async def check(self, folder: str, uids: Sequence[str]) -> dict[str, MessageState | None]:
        if not uids:
            return {}
        labels = await self._labels_by_id()
        states = await gather_bounded(
            [self._state(folder, uid, labels) for uid in uids], _LIST_CONCURRENCY
        )
        return dict(zip(uids, states, strict=True))

    @override
    async def fetch(self, folder: str, uid: str) -> MailBody:
        return await self._read(uid, {})

    @override
    async def send(self, message: OutgoingMail) -> str:
        sender = MailAddress(address=self._spec.address)
        composed = build_outgoing(sender, message)
        # Threading rides the In-Reply-To/References headers `build_outgoing` already
        # composed — Gmail's own `threadId` is a different identifier space than the RFC
        # Message-IDs a caller has, so the standard headers are the portable route.
        payload = {"raw": _b64url_encode(composed.as_bytes())}
        _ = await self._api.request("POST", "messages/send", json=payload)
        return str(composed.get("Message-ID"))

    @override
    async def flag(
        self, folder: str, uid: str, *, seen: bool | None = None, flagged: bool | None = None
    ) -> None:
        add: list[str] = []
        remove: list[str] = []
        if seen is not None:
            (remove if seen else add).append("UNREAD")
        if flagged is not None:
            (add if flagged else remove).append("STARRED")
        if not add and not remove:
            return
        _ = await self._api.request(
            "POST",
            f"messages/{uid}/modify",
            json={"addLabelIds": add, "removeLabelIds": remove},
        )

    @override
    async def move(self, folder: str, uid: str, destination: str) -> None:
        _ = await self._api.request(
            "POST",
            f"messages/{uid}/modify",
            json={"addLabelIds": [destination], "removeLabelIds": [folder]},
        )

    @override
    async def delete(self, folder: str, uid: str) -> None:
        # `trash`, not `delete`: the operator's mail should be recoverable, and Gmail's
        # hard delete is irreversible.
        _ = await self._api.request("POST", f"messages/{uid}/trash")

    @override
    async def close(self) -> None:
        await self._api.close()

    # --- internals -------------------------------------------------------------

    async def _labels_by_id(self) -> dict[str, MailLabel]:
        return {label.id: label for label in await self._labels.all()}

    async def _state(
        self, folder: str, uid: str, labels: Mapping[str, MailLabel]
    ) -> MessageState | None:
        try:
            payload = await self._api.request(
                "GET", f"messages/{uid}", params={"format": "MINIMAL"}
            )
        except MailGoneError:
            return None
        carried = _label_ids(payload)
        if folder not in carried:
            return None
        return MessageState(
            seen="UNREAD" not in carried,
            flagged="STARRED" in carried,
            labels=by_name(labels[label] for label in carried & labels.keys()),
        )

    async def _read(self, message_id: str, own: Mapping[str, MailLabel]) -> MailBody:
        """One message, with those of its labels that are in ``own``."""
        payload = await self._api.request("GET", f"messages/{message_id}", params={"format": "RAW"})
        raw = payload.get("raw")
        if not raw:
            raise MailError("that message is no longer on the server")
        body = parse_message(
            _b64url_decode(str(raw)), uid=message_id, thread_id=as_str(payload.get("threadId"))
        )
        labels = _label_ids(payload)
        snippet = snippet_of(str(payload.get("snippet") or "")) or body.header.snippet
        header = _stamp(
            body.header,
            seen="UNREAD" not in labels,
            flagged="STARRED" in labels,
            snippet=snippet,
            received_at=_internal_date(payload.get("internalDate")),
            size_bytes=as_int(payload.get("sizeEstimate")),
        )
        carried = by_name(own[label] for label in labels & own.keys())
        header = replace(header, labels=carried, server_id=message_id)
        return MailBody(header=header, text=body.text, html=body.html, attachments=body.attachments)


def _label_ids(message: Mapping[str, object]) -> set[str]:
    return {str(label) for label in as_list(message.get("labelIds")) or ()}


def _stamp(
    header: MailHeader,
    *,
    seen: bool,
    flagged: bool,
    snippet: str,
    received_at: datetime | None,
    size_bytes: int | None,
) -> MailHeader:
    """Overlay provider-authoritative fields onto a parsed header, ignoring absent ones."""
    overrides: dict[str, object] = {
        "seen": seen,
        "flagged": flagged,
        "snippet": snippet,
        "received_at": received_at,
        "size_bytes": size_bytes,
    }
    clean = {key: value for key, value in overrides.items() if value is not None}
    return replace(header, **clean)


def _internal_date(value: object) -> datetime | None:
    """Gmail's ``internalDate`` is milliseconds since the epoch — more reliable than the
    ``Date`` header, which the sender controls."""
    if not isinstance(value, str | int | float):
        return None
    try:
        return datetime.fromtimestamp(int(value) / 1000, tz=UTC)
    except ValueError:
        return None


def _b64url_encode(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode()


def _b64url_decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
