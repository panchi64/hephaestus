"""Outlook / Microsoft 365 over the Graph REST API.

Graph is the closest of the three REST-ish providers to a classic mailbox: real folders
with real ids, and a message resource that already carries structured sender, recipients
and body. So unlike Gmail (which hands back raw RFC 5322) this adapter maps Graph's JSON
straight onto the domain models, converting an HTML body through the shared
:mod:`plugins.mail.services.parse` reducer so every provider's ``MailBody.text`` means the same
thing downstream.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping, Sequence
from contextlib import suppress
from dataclasses import replace
from typing import override

import httpx2

from core.concurrency import gather_bounded
from services.shapes import as_dict, as_int, as_list, as_str, dict_list

from .errors import MailError, MailGoneError
from .graph_categories import GraphCategories, carrying, categories_on, category_of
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
    MessageState,
    OutgoingMail,
    TransportCapabilities,
)
from .parse import html_to_text, parse_utc, snippet_of
from .rest import RestApi
from .transport import LabelStore, MailTransport

_BASE_URL = "https://graph.microsoft.com/v1.0/me"

# Graph's well-known folder names → our normalized roles.
_ROLES = {
    "inbox": ROLE_INBOX,
    "sentitems": ROLE_SENT,
    "drafts": ROLE_DRAFTS,
    "deleteditems": ROLE_TRASH,
    "junkemail": ROLE_SPAM,
    "archive": ROLE_ARCHIVE,
}

_LIST_FIELDS = (
    "id,conversationId,internetMessageId,subject,from,toRecipients,ccRecipients,"
    "receivedDateTime,isRead,flag,categories,hasAttachments,bodyPreview,parentFolderId"
)
_STATE_FIELDS = "id,isRead,flag,categories,parentFolderId"
_CONCURRENCY = 4

# Where an email keeps its categories but shouldn't be listed under them.
_SET_ASIDE = ("deleteditems", "junkemail")
# How far a category's listing reads on to replace the emails left out of it.
_MAX_PAGES = 5


class GraphTransport(MailTransport):
    """A :class:`~plugins.mail.services.transport.MailTransport` over Microsoft Graph."""

    def __init__(self, spec: AccountSpec, *, client: httpx2.AsyncClient | None = None) -> None:
        self._spec: AccountSpec = spec
        self._api: RestApi = RestApi(spec, _BASE_URL, client=client)
        self._categories: GraphCategories = GraphCategories(self._api)
        self._set_aside_ids: frozenset[str] | None = None

    @override
    def capabilities(self) -> TransportCapabilities:
        return TransportCapabilities(idle=False, search=True, move=True, flags=True, threads=True)

    @override
    async def probe(self) -> None:
        _ = await self._api.request("GET", "")

    async def address(self) -> str | None:
        """The mailbox's own address, which a sign-in doesn't otherwise reveal. A personal
        account can have no ``mail``, and then signs in with its address."""
        me = await self._api.request("GET", "")
        return as_str(me.get("mail")) or as_str(me.get("userPrincipalName"))

    @override
    async def list_folders(self) -> list[MailFolder]:
        payload = await self._api.request("GET", "mailFolders", params={"$top": "100"})
        folders: list[MailFolder] = []
        for folder in dict_list(payload.get("value")):
            name = str(folder.get("displayName") or folder["id"])
            folders.append(
                MailFolder(
                    id=str(folder["id"]),
                    name=name,
                    role=_ROLES.get(name.replace(" ", "").lower(), ROLE_OTHER),
                    total=as_int(folder.get("totalItemCount")),
                    unread=as_int(folder.get("unreadItemCount")),
                )
            )
        return folders

    @override
    def labels(self) -> LabelStore:
        return self._categories

    @override
    async def list_messages(
        self, folder: str, *, limit: int = 50, known: Collection[str] = ()
    ) -> list[MailHeader]:
        listed = await self._newest(folder, limit, _LIST_FIELDS)
        return [_to_header(message) for message in listed if str(message["id"]) not in known]

    @override
    async def check(self, folder: str, uids: Sequence[str]) -> dict[str, MessageState | None]:
        if not uids:
            return {}
        # One request usually answers for all of them; whatever it leaves out has either
        # left the folder or is further down than it reaches.
        listed = await self._newest(folder, len(uids), _STATE_FIELDS)
        states: dict[str, MessageState | None] = {
            str(message["id"]): _to_state(message) for message in listed
        }
        missing = [uid for uid in uids if uid not in states]
        found = await gather_bounded([self._state(folder, uid) for uid in missing], _CONCURRENCY)
        states |= zip(missing, found, strict=True)
        return {uid: states[uid] for uid in uids}

    @override
    async def fetch(self, folder: str, uid: str) -> MailBody:
        message = await self._api.request("GET", f"messages/{uid}")
        if not message:
            raise MailError("that message is no longer on the server")
        body = as_dict(message.get("body")) or {}
        content = str(body.get("content") or "")
        is_html = str(body.get("contentType") or "").lower() == "html"
        text = html_to_text(content) if is_html else content
        return MailBody(
            header=_to_header(message),
            text=text.strip(),
            html=content if is_html else None,
            attachments=(),
        )

    @override
    async def send(self, message: OutgoingMail) -> str:
        envelope: dict[str, object] = {
            "subject": message.subject,
            "body": {"contentType": "Text", "content": message.body},
            "toRecipients": [_recipient(a) for a in message.to],
            "ccRecipients": [_recipient(a) for a in message.cc],
            "bccRecipients": [_recipient(a) for a in message.bcc],
        }
        payload: dict[str, object] = {"message": envelope, "saveToSentItems": True}
        if message.in_reply_to:
            # `sendMail` has no In-Reply-To field of its own.
            envelope["internetMessageHeaders"] = [
                {"name": "In-Reply-To", "value": message.in_reply_to},
                {
                    "name": "References",
                    "value": " ".join([*message.references, message.in_reply_to]),
                },
            ]
        _ = await self._api.request("POST", "sendMail", json=payload)
        # Graph makes the Message-ID itself, and `sendMail` doesn't return it.
        return ""

    @override
    async def flag(
        self, folder: str, uid: str, *, seen: bool | None = None, flagged: bool | None = None
    ) -> None:
        patch: dict[str, object] = {}
        if seen is not None:
            patch["isRead"] = seen
        if flagged is not None:
            patch["flag"] = {"flagStatus": "flagged" if flagged else "notFlagged"}
        if not patch:
            return
        _ = await self._api.request("PATCH", f"messages/{uid}", json=patch)

    @override
    async def move(self, folder: str, uid: str, destination: str) -> None:
        _ = await self._api.request(
            "POST", f"messages/{uid}/move", json={"destinationId": destination}
        )

    @override
    async def delete(self, folder: str, uid: str) -> None:
        # Graph's DELETE moves to Deleted Items rather than erasing — recoverable, which
        # matches how the other adapters behave.
        _ = await self._api.request("DELETE", f"messages/{uid}")

    @override
    async def close(self) -> None:
        await self._api.close()

    # --- internals -------------------------------------------------------------

    async def _newest(self, folder: str, limit: int, fields: str) -> list[dict[str, object]]:
        """The newest messages in a folder, or in a category across all of them but the deleted
        and the junk."""
        params = {
            "$top": str(limit),
            "$orderby": "receivedDateTime desc",
            "$select": fields,
        }
        category = category_of(folder)
        if category is None:
            path = f"mailFolders/{folder}/messages"
            return dict_list((await self._api.request("GET", path, params=params)).get("value"))
        params["$filter"] = carrying(category)
        set_aside = await self._set_aside()
        kept: list[dict[str, object]] = []
        for page in range(_MAX_PAGES):
            params["$skip"] = str(page * limit)
            payload = await self._api.request("GET", "messages", params=params)
            found = dict_list(payload.get("value"))
            kept += [each for each in found if each.get("parentFolderId") not in set_aside]
            if len(kept) >= limit or len(found) < limit:
                break
        return kept[:limit]

    async def _set_aside(self) -> frozenset[str]:
        """The ids of the Deleted Items and Junk folders."""
        if self._set_aside_ids is None:
            found: set[str] = set()
            for name in _SET_ASIDE:
                with suppress(MailGoneError):
                    folder = await self._api.request(
                        "GET", f"mailFolders/{name}", params={"$select": "id"}
                    )
                    found.add(str(folder.get("id")))
            self._set_aside_ids = frozenset(found)
        return self._set_aside_ids

    async def _state(self, folder: str, uid: str) -> MessageState | None:
        try:
            message = await self._api.request(
                "GET", f"messages/{uid}", params={"$select": _STATE_FIELDS}
            )
        except MailGoneError:
            return None
        state = _to_state(message)
        category = category_of(folder)
        parent = message.get("parentFolderId")
        if category is None:
            return state if parent == folder else None
        if parent in await self._set_aside():
            return None
        return state if any(label.name == category for label in state.labels) else None


def _recipient(address: MailAddress) -> dict[str, object]:
    return {"emailAddress": {"address": address.address, "name": address.name or ""}}


def _address(entry: object) -> MailAddress | None:
    email = as_dict((as_dict(entry) or {}).get("emailAddress")) or {}
    if not email.get("address"):
        return None
    return MailAddress(address=str(email["address"]), name=as_str(email.get("name")) or None)


def _addresses(entries: object) -> tuple[MailAddress, ...]:
    found = (_address(entry) for entry in (as_list(entries) or []))
    return tuple(address for address in found if address is not None)


def _to_state(message: Mapping[str, object]) -> MessageState:
    return MessageState(
        seen=bool(message.get("isRead")),
        flagged=(as_dict(message.get("flag")) or {}).get("flagStatus") == "flagged",
        labels=categories_on(message),
    )


def _to_header(message: Mapping[str, object]) -> MailHeader:
    sender = _address(message.get("from")) or MailAddress(address="unknown@invalid")
    state = _to_state(message)
    header = MailHeader(
        uid=str(message["id"]),
        sender=sender,
        subject=str(message.get("subject") or ""),
        received_at=parse_utc(message.get("receivedDateTime")),
        to=_addresses(message.get("toRecipients")),
        cc=_addresses(message.get("ccRecipients")),
        snippet=snippet_of(str(message.get("bodyPreview") or "")),
        thread_id=as_str(message.get("conversationId")),
        message_id=as_str(message.get("internetMessageId")),
        seen=state.seen,
        flagged=state.flagged,
        labels=state.labels,
        server_id=str(message["id"]),
        has_attachments=bool(message.get("hasAttachments")),
    )
    return replace(header, size_bytes=as_int(message.get("size")))
