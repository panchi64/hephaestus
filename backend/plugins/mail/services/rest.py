"""The shared plumbing behind the two REST mail adapters (Gmail, Microsoft Graph).

Unlike JMAP's, the base URL is never the operator's, so there is no SSRF to guard against.
"""

from __future__ import annotations

from collections.abc import Mapping

import httpx2

from core.serde import parse_json
from services.shapes import as_dict, dict_list

from .errors import (
    MailAuthError,
    MailError,
    MailGoneError,
    MailPermissionError,
    MailUnavailableError,
)
from .models import AccountSpec

_TIMEOUT_S = 30.0

_OVER_QUOTA = {"rateLimitExceeded", "userRateLimitExceeded", "dailyLimitExceeded"}


def _over_quota(response: httpx2.Response) -> bool:
    """Whether a 403 is Gmail's way of saying to slow down, which its body tells apart from a
    refused permission."""
    if response.status_code != 403:
        return False
    try:
        error = as_dict((as_dict(parse_json(response.content)) or {}).get("error")) or {}
    except ValueError:
        return False
    return any(detail.get("reason") in _OVER_QUOTA for detail in dict_list(error.get("errors")))


class RestApi:
    """A thin authenticated JSON client rooted at one vendor API."""

    def __init__(
        self, spec: AccountSpec, base_url: str, *, client: httpx2.AsyncClient | None = None
    ) -> None:
        self._spec: AccountSpec = spec
        self._base_url: str = base_url.rstrip("/")
        self._client: httpx2.AsyncClient | None = client
        self._owns_client: bool = client is None

    async def request(
        self,
        method: str,
        path: str,
        *,
        params: Mapping[str, str] | None = None,
        json: object = None,
        text: str | None = None,
    ) -> dict[str, object]:
        """One call, its body either ``json`` or plain ``text``."""
        token = self._spec.access_token
        if not token:
            raise MailAuthError("this account has no access token — reconnect it")
        headers = {"Authorization": f"Bearer {token}"}
        if text is not None:
            headers["Content-Type"] = "text/plain"
        client = self._http()
        try:
            response = await client.request(
                method,
                f"{self._base_url}/{path.lstrip('/')}",
                headers=headers,
                params=params,
                json=json,
                content=text,
            )
        except httpx2.HTTPError as exc:
            raise MailUnavailableError(f"could not reach the mail provider: {exc}") from exc
        return self._decode(response)

    def _decode(self, response: httpx2.Response) -> dict[str, object]:
        if response.status_code == 401:
            raise MailAuthError("the mail provider rejected this account's authorization")
        if response.status_code == 429 or _over_quota(response):
            raise MailUnavailableError("the mail provider is rate-limiting this account")
        if response.status_code == 403:
            raise MailPermissionError("the mail provider rejected this account's authorization")
        if response.status_code == 404:
            raise MailGoneError("that message is no longer on the server")
        if response.status_code >= 400:
            raise MailError(f"the mail provider returned HTTP {response.status_code}")
        if not response.content:
            return {}
        try:
            document = as_dict(parse_json(response.content))
        except ValueError as exc:
            raise MailError("the mail provider returned a malformed response") from exc
        if document is None:
            raise MailError("the mail provider returned a malformed response")
        return document

    def _http(self) -> httpx2.AsyncClient:
        if self._client is None:
            self._client = httpx2.AsyncClient(timeout=_TIMEOUT_S)
            self._owns_client = True
        return self._client

    async def close(self) -> None:
        if self._owns_client and self._client is not None:
            await self._client.aclose()
        self._client = None
