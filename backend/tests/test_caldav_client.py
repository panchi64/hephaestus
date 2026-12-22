"""The CalDAV protocol client (`services/calendar/dav.py`), driven over a mock transport."""

from __future__ import annotations

import asyncio
import re
import traceback
from collections.abc import AsyncGenerator, Callable

import httpx2
import pytest

from core import ssrf
from core.exceptions import SSRFError
from services.calendar.dav import DavCollection, DavError, DavRefused, DavUnanswered
from services.calendar.remote import failure_reason

COLLECTION = "https://dav.example.com/calendars/operator/personal/"

Handler = Callable[[httpx2.Request], httpx2.Response]


def _multistatus(*responses: str) -> bytes:
    return (
        '<?xml version="1.0"?>'
        + '<d:multistatus xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:caldav">'
        + "".join(responses)
        + "</d:multistatus>"
    ).encode()


def _object(href: str, data: str | None, etag: str = '"e1"', status: str = "200 OK") -> str:
    props = f"<d:getetag>{etag}</d:getetag>"
    if data is not None:
        props += f"<c:calendar-data>{data}</c:calendar-data>"
    return (
        f"<d:response><d:href>{href}</d:href><d:propstat><d:prop>{props}</d:prop>"
        + f"<d:status>HTTP/1.1 {status}</d:status></d:propstat></d:response>"
    )


@pytest.fixture(autouse=True)
def checked_urls(monkeypatch: pytest.MonkeyPatch) -> list[str]:
    """Records each SSRF check in place of DNS, which these tests don't exercise."""
    seen: list[str] = []

    async def record(url: str) -> None:
        seen.append(url)

    monkeypatch.setattr("services.calendar.dav.assert_public_url", record)
    return seen


def _collection(handler: Handler, *, username: str | None = "operator") -> DavCollection:
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler), follow_redirects=False)
    return DavCollection(COLLECTION, username, "hunter2", client=client)


async def test_the_listing_resolves_hrefs_and_keeps_etags(checked_urls: list[str]):
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        body = _multistatus(
            _object("/calendars/operator/personal/a.ics", "BEGIN:VCALENDAR", etag='"abc"'),
            _object("/calendars/operator/personal/", None),
        )
        return httpx2.Response(207, content=body)

    async with _collection(handler) as dav:
        listing = await dav.objects(10)

    assert listing.objects == [("BEGIN:VCALENDAR", f"{COLLECTION}a.ics", '"abc"')]
    assert not listing.truncated
    assert requests[0].method == "REPORT"
    assert requests[0].headers["depth"] == "1"
    assert checked_urls == [COLLECTION]


async def test_a_response_whose_props_are_not_found_is_skipped():
    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(207, content=_multistatus(_object("x.ics", "DATA", status="404")))

    async with _collection(handler) as dav:
        listing = await dav.objects(10)

    assert listing.objects == []


async def test_an_object_listed_without_its_content_is_named():
    gone, cut = (
        f"<d:response><d:href>{href}</d:href><d:status>HTTP/1.1 {status}</d:status></d:response>"
        for href, status in ((f"{COLLECTION}gone.ics", "404 Not Found"), (COLLECTION, "507 Full"))
    )
    whole = [
        _object(COLLECTION, None),
        _object(COLLECTION.rstrip("/"), None),
        _object("a.ics", "DATA"),
        _object("b.ics", "DATA", status="503 Busy"),
        _object("c.ics", None),
        gone,
    ]
    for responses, truncated in ((whole, False), ([*whole, cut], True)):
        body = _multistatus(*responses)
        async with _collection(lambda _, body=body: httpx2.Response(207, content=body)) as dav:
            listing = await dav.objects(10)
        assert listing.withheld == [f"{COLLECTION}b.ics", f"{COLLECTION}c.ics"]
        assert listing.truncated is truncated


async def test_the_listing_is_flagged_truncated_past_the_limit():
    def handler(_request: httpx2.Request) -> httpx2.Response:
        body = _multistatus(*(_object(f"{n}.ics", f"DATA{n}") for n in range(3)))
        return httpx2.Response(207, content=body)

    async with _collection(handler) as dav:
        listing = await dav.objects(2)

    assert [href for _, href, _ in listing.objects] == [f"{COLLECTION}0.ics", f"{COLLECTION}1.ics"]
    assert listing.truncated


async def test_a_listing_failure_raises():
    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(403)

    async with _collection(handler) as dav:
        with pytest.raises(DavError, match="HTTP 403"):
            _ = await dav.objects(10)


async def test_an_oversized_response_is_refused(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("services.calendar.dav.MAX_LISTING_BYTES", 100)

    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(207, content=_multistatus(_object("a.ics", "X" * 200)))

    async with _collection(handler) as dav:
        with pytest.raises(DavError, match="too large"):
            _ = await dav.objects(10)


@pytest.mark.parametrize("listing", [True, False])
async def test_a_server_that_trickles_its_answer_is_given_up_on(
    listing: bool, monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr("services.calendar.dav.REQUEST_S", 0.05)

    async def trickle() -> AsyncGenerator[bytes]:
        while True:
            yield b" "
            await asyncio.sleep(0.005)

    def handler(request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(207 if request.method == "REPORT" else 200, content=trickle())

    async with asyncio.timeout(5), _collection(handler) as dav:
        with pytest.raises(DavUnanswered, match="took too long"):
            _ = await (dav.objects(10) if listing else dav.fetch(f"{COLLECTION}a.ics"))


async def test_an_external_entity_is_never_resolved():
    def handler(_request: httpx2.Request) -> httpx2.Response:
        body = (
            b'<?xml version="1.0"?><!DOCTYPE d:multistatus '
            + b'[<!ENTITY x SYSTEM "file:///etc/passwd">]>'
            + b'<d:multistatus xmlns:d="DAV:">&x;</d:multistatus>'
        )
        return httpx2.Response(207, content=body)

    async with _collection(handler) as dav:
        with pytest.raises(DavError, match="not valid XML"):
            _ = await dav.objects(10)


async def test_put_creates_the_object_without_overwriting(checked_urls: list[str]):
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(201, headers={"ETag": '"new"'})

    async with _collection(handler) as dav:
        href, etag = await dav.put("a1@local", "BEGIN:VCALENDAR")

    assert href == f"{COLLECTION}a1@local.ics"
    assert etag == '"new"'
    assert requests[0].method == "PUT"
    assert requests[0].headers["if-none-match"] == "*"
    assert requests[0].content == b"BEGIN:VCALENDAR"
    assert checked_urls == [href]


async def test_a_uid_unsafe_in_a_path_is_named_by_its_hash():
    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(201)

    async with _collection(handler) as dav:
        href, _ = await dav.put("abc/123@example.com", "BEGIN:VCALENDAR")
        again, _ = await dav.put("abc/123@example.com", "BEGIN:VCALENDAR")

    name = href.removeprefix(COLLECTION)
    assert re.fullmatch(r"[0-9a-f]{64}\.ics", name)
    assert again == href


async def test_put_without_an_etag_header_returns_none():
    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(204)

    async with _collection(handler) as dav:
        _, etag = await dav.put("a", "BEGIN:VCALENDAR")

    assert etag is None


async def test_a_refused_put_raises():
    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(412)

    async with _collection(handler) as dav:
        with pytest.raises(DavRefused, match="HTTP 412"):
            _ = await dav.put("a", "BEGIN:VCALENDAR")


@pytest.mark.parametrize(("etag", "header"), [('"e1"', '"e1"'), ('W/"e1"', None), (None, None)])
async def test_delete_is_guarded_by_a_strong_etag(etag: str | None, header: str | None):
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(204)

    async with _collection(handler) as dav:
        await dav.delete(f"{COLLECTION}a.ics", etag)

    assert [(r.method, str(r.url)) for r in requests] == [("DELETE", f"{COLLECTION}a.ics")]
    assert requests[0].headers.get("if-match") == header


@pytest.mark.parametrize(
    ("collection", "destination"),
    [
        ("https://dav.example.com/calendários/work", "/calend%C3%A1rios/work/a.ics"),
        ("https://op:hunter2@dav.example.com/work/", "/work/a.ics"),
    ],
)
async def test_a_move_names_its_target_in_ascii_and_without_a_password(
    collection: str, destination: str
):
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(201)

    async with _collection(handler) as dav:
        moved = await dav.move(f"{COLLECTION}a.ics", None, "a", collection)

    assert requests[0].headers["destination"] == f"https://dav.example.com{destination}"
    assert moved is not None and "hunter2" not in moved


async def test_deleting_an_object_already_gone_succeeds():
    async with _collection(lambda _request: httpx2.Response(404)) as dav:
        await dav.delete(f"{COLLECTION}a.ics", None)


@pytest.mark.parametrize(("status", "reason"), [(412, "changed on the server"), (403, "HTTP 403")])
async def test_a_refused_delete_raises(status: int, reason: str):
    async with _collection(lambda _request: httpx2.Response(status)) as dav:
        with pytest.raises(DavRefused, match=reason):
            await dav.delete(f"{COLLECTION}a.ics", '"e1"')


@pytest.mark.parametrize(
    "href",
    [
        "https://elsewhere.example.net/calendars/operator/personal/a.ics",
        "https://dav.example.com/calendars/operator/work/a.ics",
        f"{COLLECTION}../work/a.ics",
        f"{COLLECTION}%2e%2e/work/a.ics",
        f"{COLLECTION}%2e",
        f"{COLLECTION}/",
        f"{COLLECTION}a.ics/",
        COLLECTION,
    ],
)
async def test_a_delete_outside_the_collection_is_refused_not_skipped(href: str):
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        # The listing names the collection itself, as some servers' do.
        return httpx2.Response(207, content=_multistatus(_object(COLLECTION, None)))

    async with _collection(handler) as dav:
        with pytest.raises(DavRefused):
            await dav.delete(href, None)

    assert {(r.method, r.url.host) for r in requests} <= {("REPORT", "dav.example.com")}


async def test_an_object_an_alias_lists_elsewhere_is_deleted_there():
    listed = "/calendars/users/42/a.ics"
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        if request.method == "REPORT":
            return httpx2.Response(207, content=_multistatus(_object(listed, "DATA")))
        return httpx2.Response(204)

    async with _collection(handler) as dav:
        [(_, href, etag)] = (await dav.objects(10)).objects
        await dav.delete(href, etag)

    assert (requests[-1].method, requests[-1].url.path) == ("DELETE", listed)


async def test_a_plain_http_href_is_reached_over_the_collections_https():
    """A server behind a TLS proxy doesn't know it is reached by https."""
    requests: list[httpx2.Request] = []
    plain = f"{COLLECTION.replace('https', 'http')}a.ics"

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        if request.method == "REPORT":
            return httpx2.Response(207, content=_multistatus(_object(plain, "DATA")))
        return httpx2.Response(204)

    async with _collection(handler) as dav:
        [(_, href, _)] = (await dav.objects(10)).objects
        await dav.delete(href, None)
        await dav.delete(plain, None)

    assert href == f"{COLLECTION}a.ics"
    assert {request.url.scheme for request in requests} == {"https"}


async def test_a_deletion_the_server_only_partly_made_is_refused():
    async with _collection(lambda _request: httpx2.Response(207)) as dav:
        with pytest.raises(DavRefused, match="HTTP 207"):
            await dav.delete(f"{COLLECTION}a.ics", None)


async def test_an_object_is_fetched_and_replaced_at_its_version():
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        if request.method == "GET":
            return httpx2.Response(
                200, content="SUMMARY:Café\r\n".encode(), headers={"ETag": '"1"'}
            )
        return httpx2.Response(204, headers={"ETag": '"2"'})

    async with _collection(handler) as dav:
        document, etag = await dav.fetch(f"{COLLECTION}a.ics")
        written = await dav.replace(f"{COLLECTION}a.ics", document, etag)

    assert (document, etag, written) == ("SUMMARY:Café\r\n", '"1"', '"2"')
    get, put = requests
    assert get.headers["accept-encoding"] == "identity"
    assert put.headers["if-match"] == '"1"'
    assert "if-none-match" not in put.headers
    assert put.content == "SUMMARY:Café\r\n".encode()


@pytest.mark.parametrize(
    ("status", "reason"), [(404, "no longer on the server"), (403, "HTTP 403")]
)
async def test_an_object_that_cannot_be_fetched_raises(status: int, reason: str):
    async with _collection(lambda _request: httpx2.Response(status)) as dav:
        with pytest.raises(DavRefused, match=reason):
            _ = await dav.fetch(f"{COLLECTION}a.ics")


@pytest.mark.parametrize(("status", "reason"), [(412, "changed on the server"), (403, "HTTP 403")])
async def test_a_refused_replacement_raises(status: int, reason: str):
    async with _collection(lambda _request: httpx2.Response(status)) as dav:
        with pytest.raises(DavRefused, match=reason):
            _ = await dav.replace(f"{COLLECTION}a.ics", "DATA", '"e1"')


@pytest.mark.parametrize(
    "location",
    [
        "/login?token=hunter2",
        "//op:hunter2@dav.example.net/",
        "//op:2024/hunter2@dav.example.net/",
        "https://op:hunter/2@dav.example.net/",
        "//[hunter2/",
        "https://op:hunter2 x@dav.example.net/",
    ],
)
async def test_a_redirect_never_quotes_a_secret(location: str):
    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(302, headers={"Location": location})

    async with _collection(handler) as dav:
        with pytest.raises(DavError, match="redirected") as refusal:
            _ = await dav.objects(10)

    assert "hunter" not in str(refusal.value)
    assert "hunter" not in failure_reason(refusal.value)


async def test_a_redirect_says_where_to_link_the_calendar():
    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(302, headers={"Location": "https://dav.example.net:8443"})

    async with _collection(handler) as dav:
        with pytest.raises(DavError) as refusal:
            _ = await dav.objects(10)

    assert "redirected to https://dav.example.net:8443 instead" in failure_reason(refusal.value)


async def test_a_password_in_the_saved_url_never_reaches_a_delete_failure(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setattr("services.calendar.dav.assert_public_url", ssrf.assert_public_url)
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(lambda _: httpx2.Response(204)))
    async with DavCollection("https://op:hunter2/x@h.invalid/cal/", None, None, client=client) as d:
        with pytest.raises(SSRFError) as refusal:
            await d.delete("https://h.invalid/cal/a.ics", None)

    assert "hunter" not in "".join(traceback.format_exception(refusal.value))


def _challenging(*challenges: str, accepts: str) -> tuple[Handler, list[str]]:
    """A server that answers 401 with ``challenges`` until it sees the ``accepts`` scheme."""
    schemes: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        auth = request.headers["authorization"] if "authorization" in request.headers else ""
        schemes.append(auth.split(" ")[0])
        if auth.startswith(f"{accepts} "):
            return httpx2.Response(207, content=_multistatus())
        return httpx2.Response(401, headers=[("WWW-Authenticate", c) for c in challenges])

    return handler, schemes


_DIGEST = 'Digest realm="dav", nonce="abc", qop="auth"'


async def test_no_credential_is_sent_before_a_digest_challenge():
    handler, schemes = _challenging(_DIGEST, accepts="Digest")

    async with _collection(handler) as dav:
        _ = await dav.objects(10)
        _ = await dav.objects(10)

    assert schemes == ["", "Digest", "Digest"]


async def test_a_basic_challenge_is_answered_with_basic():
    handler, schemes = _challenging('Basic realm="dav"', accepts="Basic")

    async with _collection(handler) as dav:
        _ = await dav.objects(10)
        _ = await dav.objects(10)

    assert schemes == ["", "Basic", "Basic"]


async def test_digest_is_preferred_when_both_schemes_are_offered():
    handler, schemes = _challenging('Basic realm="dav"', _DIGEST, accepts="Digest")

    async with _collection(handler) as dav:
        _ = await dav.objects(10)

    assert "Basic" not in schemes
    assert schemes[-1] == "Digest"


async def test_both_schemes_in_one_header_still_authenticate():
    handler, schemes = _challenging(f'Basic realm="dav", {_DIGEST}', accepts="Basic")

    async with _collection(handler) as dav:
        listing = await dav.objects(10)

    assert listing.objects == []
    assert schemes[-1] == "Basic"


async def test_a_transport_failure_raises_dav_error():
    def handler(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectTimeout("timed out", request=request)

    async with _collection(handler) as dav:
        with pytest.raises(DavError, match="could not reach"):
            _ = await dav.objects(10)


async def test_a_private_address_is_refused_before_any_request(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr("services.calendar.dav.assert_public_url", ssrf.assert_public_url)
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(207, content=_multistatus())

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(handler))
    async with DavCollection("http://127.0.0.1:8080/dav/", "operator", "pw", client=client) as dav:
        with pytest.raises(SSRFError):
            _ = await dav.objects(10)

    assert requests == []


async def test_a_redirect_is_refused_not_followed():
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(301, headers={"Location": "http://10.0.0.5/dav/"})

    async with _collection(handler) as dav:
        with pytest.raises(DavError, match="10.0.0.5"):
            _ = await dav.objects(10)

    assert len(requests) == 1


async def test_no_credentials_sends_no_authorization():
    requests: list[httpx2.Request] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(207, content=_multistatus())

    async with _collection(handler, username=None) as dav:
        _ = await dav.objects(10)

    assert "authorization" not in requests[0].headers
