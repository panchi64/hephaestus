"""``/mail/oauth`` — setting up the Google and Microsoft clients, and signing in with them."""

from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from core.exceptions import NotFoundError, gone
from routes import deps
from routes.camel import CamelModel
from routes.deps import OPERATOR_ID

from .routes import AccountOut, account_out, fail
from .services import MailError
from .services.signin import MailSignIn

router = APIRouter(prefix="/mail/oauth", tags=["mail"])


class OAuthClientOut(CamelModel):
    service: str
    label: str
    client_id: str
    has_secret: bool  # never the secret itself
    console_url: str


class OAuthClientSet(BaseModel):
    client_id: str
    client_secret: str | None = None


class SignInStart(BaseModel):
    service: str
    # Where the app is open, such as `http://localhost:5173`.
    origin: str
    name: str = ""
    account_id: str | None = None


class SignInStarted(CamelModel):
    url: str


class SignInFinish(BaseModel):
    state: str
    code: str


async def _clients(request: Request) -> list[OAuthClientOut]:
    return [
        OAuthClientOut(
            service=view.service,
            label=view.label,
            client_id=view.client_id,
            has_secret=view.has_secret,
            console_url=view.console_url,
        )
        for view in await deps.service(request, MailSignIn).clients(OPERATOR_ID)
    ]


@router.get("/clients", response_model=list[OAuthClientOut])
async def list_clients(request: Request) -> list[OAuthClientOut]:
    return await _clients(request)


@router.put("/clients/{service}", response_model=OAuthClientOut)
async def save_client(service: str, body: OAuthClientSet, request: Request) -> OAuthClientOut:
    client_id = body.client_id.strip()
    if not client_id:
        raise HTTPException(status_code=422, detail="Enter the client ID.")
    try:
        await deps.service(request, MailSignIn).save_client(
            OPERATOR_ID,
            service,
            client_id=client_id,
            client_secret=(body.client_secret or "").strip() or None,
        )
    except NotFoundError:
        raise gone("sign-in service") from None
    return next(client for client in await _clients(request) if client.service == service)


@router.post("/start", response_model=SignInStarted)
async def start_sign_in(body: SignInStart, request: Request) -> SignInStarted:
    try:
        url = await deps.service(request, MailSignIn).start(
            OPERATOR_ID,
            body.service,
            origin=body.origin,
            name=body.name.strip(),
            account_id=body.account_id,
        )
    except NotFoundError:
        raise gone("mail account" if body.account_id else "sign-in service") from None
    except MailError as exc:
        raise fail(exc) from exc
    return SignInStarted(url=url)


@router.post("/finish", response_model=AccountOut)
async def finish_sign_in(body: SignInFinish, request: Request) -> AccountOut:
    try:
        view = await deps.service(request, MailSignIn).finish(
            OPERATOR_ID, state=body.state, code=body.code
        )
    except NotFoundError:
        raise gone("mail account") from None
    except MailError as exc:
        raise fail(exc) from exc
    return account_out(view)
