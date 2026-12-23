"""A minimal async CalDAV client: list, read, write and delete a collection's events (RFC 4791).

The collection URL is operator-supplied, so every request re-runs the SSRF guard and no
redirect is followed: a public host that answers with a 3xx to a LAN address would
otherwise be reached.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import xml.etree.ElementTree as ElementTree
from collections.abc import AsyncGenerator
from contextlib import aclosing, asynccontextmanager
from dataclasses import dataclass, field
from types import TracebackType
from typing import Self
from urllib.parse import unquote, urljoin, urlsplit, urlunsplit

import httpx2

from core.net import ResponseTooLarge, header, iter_capped
from core.ssrf import assert_public_url, bare_url

# Read up to the object limit, so this only bounds a pathological listing.
MAX_LISTING_BYTES = 64 * 1024 * 1024
MAX_OBJECT_BYTES = 8 * 1024 * 1024
MAX_PROPERTY_BYTES = 256 * 1024
CHANGED = "the event changed on the server; sync, then try again"
# Answers of a server that doesn't move objects between these calendars. A 502 can mean it too
# (RFC 4918 §9.9.4), but a gateway also gives one for a move that went through.
_NO_MOVE = (403, 405, 409, 501)
_GONE = (404, 410)

# For the server's next byte, and for a whole request: one that trickles its answer would
# otherwise hold the calendar for as long as it likes.
_TIMEOUT_S = 30.0
REQUEST_S = 120.0
_NS = {"d": "DAV:", "c": "urn:ietf:params:xml:ns:caldav"}
_RESPONSE = "{DAV:}response"
_CALENDAR_QUERY = """<?xml version="1.0" encoding="utf-8"?>
<c:calendar-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">
  <d:prop>{props}</d:prop>
  <c:filter><c:comp-filter name="VCALENDAR"><c:comp-filter name="VEVENT"/></c:comp-filter>
  </c:filter>
</c:calendar-query>"""
_PROPFIND = """<?xml version="1.0" encoding="utf-8"?>
<d:propfind xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav"><d:prop><{prop}/></d:prop>
</d:propfind>"""
# Apache-fronted servers reject an encoded `/` in a path by default, so a UID outside this
# set is named by its hash. The UID inside the ICS is what identifies the event.
_SAFE_NAME = re.compile(r"[A-Za-z0-9._@-]{1,200}")
_OFFERS_BASIC = re.compile(r"(?:^|,)\s*basic\b", re.IGNORECASE)


class DavError(Exception):
    """The CalDAV server couldn't be used: unreachable, redirected, or an unusable answer.
    From a write, it leaves open whether the server made the change."""


class DavFailed(DavError):
    """The server answered with an error of its own (5xx)."""

    def __init__(self, message: str, status: int) -> None:
        super().__init__(message)
        self.status: int = status


class DavNotSent(DavError):
    """The request changed nothing: it never reached the server, or was redirected."""


class DavUnanswered(DavError):
    """The request may have reached the server, but no answer came. A write may still be
    carried out."""


class OutcomeUnknown(DavError):
    """Whether the server made a change can't be told: it may still make it, or what it holds
    now couldn't be read."""


class DavRefused(DavError):
    """The server answered, and refused this one request."""


class DavConflict(DavRefused):
    """The object isn't in the state a write asked for. A proxy that sends a write twice gets
    this for one that went through."""


class DavGone(DavRefused):
    """The object is not on the server any more."""


@dataclass(frozen=True)
class RemoteListing:
    """The collection's objects as ``(ics, href, etag)``.

    ``truncated`` means the listing isn't the server's whole inventory, so the UIDs it holds
    must not drive local deletions. ``withheld`` are the hrefs of objects that are on the
    server but came without their content.
    """

    objects: list[tuple[str, str, str | None]]
    truncated: bool = False
    withheld: list[str] = field(default_factory=list)


class DavCollection:
    """One CalDAV calendar collection, opened at its URL with no principal discovery.

    No credential is sent until the server challenges. Digest is answered when offered,
    otherwise Basic, and the chosen scheme is kept for the rest of the session.
    """

    def __init__(
        self,
        url: str,
        username: str | None,
        password: str | None,
        *,
        client: httpx2.AsyncClient | None = None,
    ) -> None:
        self._url: str = url if url.endswith("/") else f"{url}/"
        self._owns_client: bool = client is None
        self._client: httpx2.AsyncClient = client or httpx2.AsyncClient(
            timeout=_TIMEOUT_S, follow_redirects=False
        )
        secret = password or ""
        # DigestAuth only sends credentials in answer to a Digest challenge.
        self._auth: httpx2.Auth | None = httpx2.DigestAuth(username, secret) if username else None
        self._basic: httpx2.Auth | None = httpx2.BasicAuth(username, secret) if username else None

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        if self._owns_client:
            await self._client.aclose()

    async def objects(self, limit: int) -> RemoteListing:
        """Every event object in the collection, up to ``limit``.

        Reading stops at the limit.
        """
        objects: list[tuple[str, str, str | None]] = []
        withheld: list[str] = []
        truncated = False
        async with aclosing(self._listing("<c:calendar-data/>")) as responses:
            async for response in responses:
                href = self._listed_address(response)
                data, etag = _ok_props(response)
                if href is not None and data:
                    if len(objects) >= limit:
                        return RemoteListing(objects, truncated=True, withheld=withheld)
                    objects.append((data, href, etag))
                    continue
                status = _response_status(response)
                if href is None or status == 507:
                    # A 507 is how a server says it cut the listing short.
                    truncated = True
                elif status not in _GONE and not f"{href}/".endswith(("//", self._url)):
                    withheld.append(href)
        return RemoteListing(objects, truncated, withheld)

    async def fetch(self, href: str) -> tuple[str, str | None]:
        """One object as ``(ics, etag)``. Raises :class:`DavGone` when it is gone, and another
        :class:`DavRefused` when the server won't give it."""
        address = await self._address(href)
        # Some servers mark the etag of a compressed answer, which then matches no other.
        headers = {"Accept": "text/calendar", "Accept-Encoding": "identity"}
        async with self._open("GET", address, headers, b"") as response:
            if response.status_code in _GONE:
                raise DavGone("the event is no longer on the server; sync to remove it here")
            _raise_for_failure(response)
            if response.status_code != 200:
                raise DavRefused(f"the server refused to show the event: {_status(response)}")
            try:
                async with aclosing(iter_capped(response, MAX_OBJECT_BYTES)) as chunks:
                    body = b"".join([chunk async for chunk in chunks])
                return body.decode(), header(response.headers, "etag")
            except ResponseTooLarge as exc:
                raise DavError(f"the server's copy of the event is too large: {exc}") from exc
            except UnicodeDecodeError as exc:
                raise DavError("the server's copy of the event can't be read") from exc

    async def replace(self, href: str, ics: str, etag: str | None) -> str | None:
        """Overwrite one object, unless it changed since ``etag``, and return its new etag.
        Raises :class:`DavRefused` when the server declines, or the object would be too large to
        be read back."""
        content = _content(ics)
        address = await self._address(href)
        headers = {"Content-Type": "text/calendar; charset=utf-8", **_unchanged_since(etag)}
        async with self._open("PUT", address, headers, content) as response:
            _raise_for_failure(response)
            if response.status_code == 412:
                raise DavConflict(CHANGED)
            if response.status_code not in (200, 201, 204):
                # RFC 6638 answers a guest's change to the organizer's event with a 403.
                whose = ", as it does when someone else organizes the event"
                raise DavRefused(
                    f"the server refused the change: {_status(response)}"
                    + (whose if response.status_code == 403 else "")
                )
            return header(response.headers, "etag")

    async def put(self, uid: str, ics: str) -> tuple[str, str | None]:
        """Create the event in the collection and return its href and etag.

        ``If-None-Match: *`` makes the server refuse to overwrite an existing object.
        Raises :class:`DavRefused` when the server declines this event, or it is too large to be
        read back.
        """
        content = _content(ics)
        href = self.address_for(uid)
        headers = {"Content-Type": "text/calendar; charset=utf-8", "If-None-Match": "*"}
        async with self._open("PUT", href, headers, content) as response:
            _raise_for_failure(response)
            if not 200 <= response.status_code < 300:
                refusal = DavConflict if response.status_code == 412 else DavRefused
                raise refusal(f"the server refused the event: {_status(response)}")
            return href, header(response.headers, "etag")

    async def delete(self, href: str, etag: str | None) -> None:
        """Delete one object, unless it changed since ``etag``. One already gone is fine.
        Raises :class:`DavConflict` when it changed or, since that matches no etag either
        (RFC 9110 §13.1.1), is gone, and another :class:`DavRefused` when the server declines."""
        address = await self._address(href)
        async with self._open("DELETE", address, _unchanged_since(etag), b"") as response:
            _raise_for_failure(response)
            if response.status_code == 412:
                raise DavConflict(CHANGED)
            # A 207 reports what could not be deleted.
            if response.status_code not in (200, 202, 204, *_GONE):
                raise DavRefused(f"the server refused the deletion: {_status(response)}")

    async def move(self, href: str, etag: str | None, uid: str, collection: str) -> str | None:
        """Move one object, unless it changed since ``etag``, to another collection of the same
        account, and return its new href, or ``None`` when the server can't.

        A scheduling server tells no guest about a move between calendars (RFC 6638 §3.2.3.4),
        as it would about a deletion.
        """
        address = await self._address(href)
        await assert_public_url(collection)
        target = _object_address(collection, uid)
        if _on_origin(self._url, target) != target:
            return None
        # A header is ASCII, and the client's own form of an address escapes the rest.
        destination = str(httpx2.URL(target))
        headers = {"Destination": destination, "Overwrite": "F", **_unchanged_since(etag)}
        async with self._open("MOVE", address, headers, b"") as response:
            if response.status_code in _NO_MOVE:
                return None
            _raise_for_failure(response)
            if response.status_code == 412:
                raise DavConflict(CHANGED)
            if response.status_code in _GONE:
                raise DavConflict(f"the server refused the move: {_status(response)}")
            if response.status_code not in (200, 201, 204):
                raise DavRefused(f"the server refused the move: {_status(response)}")
            return target

    async def own_addresses(self) -> set[str]:
        """Every address the server knows the signed-in user by (RFC 6638 §2.4.1), as written,
        empty when it doesn't offer them. Raises :class:`DavError` when they can't be read."""
        [principal, *_] = [*await self._linked(self._url, "d:current-user-principal"), None]
        if principal is None:
            return set()
        try:
            address = _on_origin(self._url, urljoin(self._url, principal))
        except ValueError:
            address = None
        if address is None:
            raise DavError("the server names an account at an address this sign-in must not go to")
        return set(await self._linked(address, "c:calendar-user-address-set"))

    async def _linked(self, url: str, prop: str) -> list[str]:
        """The hrefs in one property of the resource at ``url``."""
        headers = {"Depth": "0", "Content-Type": "application/xml; charset=utf-8"}
        query = _PROPFIND.format(prop=prop).encode()
        async with self._open("PROPFIND", url, headers, query) as response:
            if response.status_code != 207:
                raise DavError(f"reading the account failed: {_status(response)}")
            try:
                async with aclosing(iter_capped(response, MAX_PROPERTY_BYTES)) as chunks:
                    root = ElementTree.fromstring(b"".join([chunk async for chunk in chunks]))
            except (ElementTree.ParseError, ResponseTooLarge) as exc:
                raise DavError("the server's description of the account can't be read") from exc
        return [
            href.text.strip()
            for propstat in root.iterfind("d:response/d:propstat", _NS)
            if _is_ok(propstat)
            for href in propstat.iterfind(f"d:prop/{prop}/d:href", _NS)
            if href.text and href.text.strip()
        ]

    def address_for(self, uid: str) -> str:
        """Where `put` creates the event with this ``UID``."""
        return _object_address(self._url, uid)

    async def _address(self, href: str) -> str:
        """Where to reach an object by the ``href`` a listing gave.

        One outside the collection's URL is used only if the collection lists it now: the URL
        may be an alias, or the ``href`` may be left from another calendar on this server.
        Raises :class:`DavRefused` otherwise, and for another origin, where this collection's
        credentials must not go.
        """
        # Before any parsing: the parser's error quotes a password saved in the URL.
        await assert_public_url(self._url)
        address = _on_origin(self._url, href)
        if address is None:
            raise DavRefused(
                "the event is at another address than its calendar, where this calendar's "
                + "sign-in must not go"
            )
        if _is_inside(self._url, address):
            return address
        # A listing may name the collection itself, which must never be written or deleted.
        path = unquote(httpx2.URL(address).path)
        if _is_plain(path.removeprefix("/")) and address != self._url.rstrip("/"):
            async with aclosing(self._listing()) as responses:
                async for response in responses:
                    if self._listed_address(response) == address:
                        return address
        raise DavRefused("the event is not in the linked calendar on the server; sync, then retry")

    async def _listing(self, extra: str = "") -> AsyncGenerator[ElementTree.Element]:
        """The collection's answer for each event object: its etag and the ``extra`` props.

        Parsed as it streams, so no single parse holds the event loop for the whole listing.
        An element is emptied once the caller asks for the next.
        """
        headers = {"Depth": "1", "Content-Type": "application/xml; charset=utf-8"}
        query = _CALENDAR_QUERY.format(props=f"<d:getetag/>{extra}").encode()
        async with self._open("REPORT", self._url, headers, query) as response:
            if response.status_code != 207:
                raise DavError(f"listing the calendar failed: {_status(response)}")
            # The body is untrusted. Expat resolves no external entity and caps entity
            # amplification, so XXE and billion-laughs both surface as ParseError.
            parser: ElementTree.XMLPullParser[ElementTree.Element] = ElementTree.XMLPullParser(
                events=("end",)
            )
            try:
                async with aclosing(iter_capped(response, MAX_LISTING_BYTES)) as chunks:
                    async for chunk in chunks:
                        parser.feed(chunk)
                        for event in parser.read_events():
                            element = event[-1]
                            if not isinstance(element, ElementTree.Element):
                                continue
                            if element.tag != _RESPONSE:
                                continue
                            yield element
                            element.clear()
                parser.close()
            except ElementTree.ParseError as exc:
                raise DavError(f"the server's listing is not valid XML: {exc}") from exc
            except ResponseTooLarge as exc:
                raise DavError(f"the server's listing is too large: {exc}") from exc

    def _listed_address(self, response: ElementTree.Element) -> str | None:
        """Where a listed object is, on the collection's own origin when it can be."""
        href = response.findtext("d:href", namespaces=_NS)
        if not href:
            return None
        try:
            listed = urljoin(self._url, href.strip())
        except ValueError:
            raise DavError("the server listed an event at an address that can't be read") from None
        return _on_origin(self._url, listed) or listed

    @asynccontextmanager
    async def _open(
        self, method: str, url: str, headers: dict[str, str], content: bytes
    ) -> AsyncGenerator[httpx2.Response]:
        """Send one request and yield its unread response; transport failures become DavError."""
        try:
            async with asyncio.timeout(REQUEST_S):
                await assert_public_url(url)
                response = await self._send(method, url, headers, content)
                try:
                    if (
                        response.status_code == 401
                        and self._basic is not None
                        and self._auth is not self._basic
                        and _OFFERS_BASIC.search(header(response.headers, "www-authenticate") or "")
                    ):
                        await response.aclose()
                        self._auth = self._basic
                        response = await self._send(method, url, headers, content)
                    if 300 <= response.status_code < 400:
                        raise DavNotSent(
                            f"the server redirected to {_target(url, response)} instead; "
                            + "link the calendar to that address"
                        )
                    yield response
                finally:
                    await response.aclose()
        except TimeoutError:
            raise DavUnanswered("the CalDAV server took too long to answer") from None
        except (httpx2.ConnectError, httpx2.ConnectTimeout, httpx2.PoolTimeout) as exc:
            raise DavNotSent(f"could not reach the CalDAV server: {exc}") from exc
        except httpx2.HTTPError as exc:
            raise DavUnanswered(f"could not reach the CalDAV server: {exc}") from exc
        except httpx2.InvalidURL:
            # Not chained: the parser's error quotes the part it couldn't read.
            raise DavError("the event's address on the server can't be read") from None

    async def _send(
        self, method: str, url: str, headers: dict[str, str], content: bytes
    ) -> httpx2.Response:
        request = self._client.build_request(method, url, headers=headers, content=content)
        return await self._client.send(request, auth=self._auth, stream=True)


def _on_origin(collection: str, href: str) -> str | None:
    """``href`` as an address on the collection's own origin, or ``None`` when it is on another.

    A server behind a TLS proxy may name its objects by `http://`; those are reached by the
    collection's `https://`.
    """
    try:
        base, target = httpx2.URL(collection), httpx2.URL(href)
    except httpx2.InvalidURL:
        return None
    if target.host != base.host:
        return None
    if (target.scheme, target.port) == (base.scheme, base.port):
        return href
    if (base.scheme, target.scheme) == ("https", "http") and target.port in (None, base.port):
        return str(target.copy_with(scheme="https", port=base.port))
    return None


def _is_inside(collection: str, address: str) -> bool:
    """Whether ``address``, on the collection's origin, names an object under it."""
    root, path = (unquote(httpx2.URL(url).path) for url in (collection, address))
    return path.startswith(root) and _is_plain(path.removeprefix(root))


def _is_plain(path: str) -> bool:
    """Whether a decoded path has no segment that a server could resolve to a collection."""
    return not {"", ".", ".."} & set(path.split("/"))


def _content(ics: str) -> bytes:
    """An object to write. One that `DavCollection.fetch` would not read back is refused, because
    it could then be neither changed nor deleted from here."""
    content = ics.encode()
    if len(content) > MAX_OBJECT_BYTES:
        limit = MAX_OBJECT_BYTES // (1024 * 1024)
        raise DavRefused(
            f"the event would take more than {limit} MB on the server, too much to be changed "
            + "again from here; attachments count once for each date changed on its own"
        )
    return content


def _unchanged_since(etag: str | None) -> dict[str, str]:
    """The header that makes a write fail if the object changed. `If-Match` never matches a
    weak etag, so with one it is left out."""
    return {} if etag is None or etag.startswith("W/") else {"If-Match": etag}


def _target(url: str, response: httpx2.Response) -> str:
    """Where a redirect points, safe to quote."""
    location = header(response.headers, "location")
    if location is None:
        return "another address"
    try:
        return bare_url(urljoin(url, location))
    except ValueError:
        return "an unreadable address"


def _raise_for_failure(response: httpx2.Response) -> None:
    """Raise for a 5xx. It is no refusal: a gateway answers so for a write that went through."""
    if response.status_code >= 500:
        raise DavFailed(f"the server failed: {_status(response)}", response.status_code)


def _status(response: httpx2.Response) -> str:
    return f"HTTP {response.status_code}"


def _named(uid: str) -> str:
    if _SAFE_NAME.fullmatch(uid):
        return f"{uid}.ics"
    return f"{hashlib.sha256(uid.encode()).hexdigest()}.ics"


def _object_address(collection: str, uid: str) -> str:
    """Where the event with this ``UID`` goes in a collection, without the sign-in its URL may
    hold: the address is stored, and sent in a header."""
    root = collection if collection.endswith("/") else f"{collection}/"
    parts = urlsplit(urljoin(root, _named(uid)))
    return urlunsplit(parts._replace(netloc=parts.netloc.rpartition("@")[2]))


def _response_status(response: ElementTree.Element) -> int | None:
    """The status a listing gives an object as a whole, when it gives one."""
    code = response.findtext("d:status", default="", namespaces=_NS).split()[1:2]
    return int(code[0]) if code and code[0].isdecimal() else None


def _is_ok(propstat: ElementTree.Element) -> bool:
    status = propstat.findtext("d:status", default="", namespaces=_NS).split()
    return status[1:2] == ["200"]


def _ok_props(response: ElementTree.Element) -> tuple[str | None, str | None]:
    """The ``calendar-data`` and ``getetag`` a response reports under a 200 status."""
    data: str | None = None
    etag: str | None = None
    for propstat in response.iterfind("d:propstat", _NS):
        if not _is_ok(propstat):
            continue
        data = propstat.findtext("d:prop/c:calendar-data", namespaces=_NS) or data
        etag = propstat.findtext("d:prop/d:getetag", namespaces=_NS) or etag
    return data, etag.strip() if etag else None
