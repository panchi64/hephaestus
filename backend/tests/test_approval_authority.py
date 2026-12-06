"""Which approvals only the operator's own session may give: a once-only call, and any
call whose arguments the approval replaces. An API token may approve the rest."""

from __future__ import annotations

import httpx2
import pytest
from fastapi import FastAPI

from services.exits import ONCE_KEY

from ._helpers import await_parked, client_app, parked_turn, swap_tool_catalog
from ._json import json_body, json_list, s
from .test_approval_routes import danger_categories, install_sensitive_tool

_ROUTE = "/runs/{run_id}/approve"


async def _operator_and_token(client: httpx2.AsyncClient) -> dict[str, str]:
    _ = await client.post("/setup", json={"password": "the-password"})
    issued = await client.post("/tokens", json={"label": "cli", "scopes": ["chat"]})
    return {"Authorization": f"Bearer {s(json_body(issued)['token'])}"}


async def _park(
    client: httpx2.AsyncClient, app: FastAPI, *, once: bool = False
) -> tuple[str, str, str | None]:
    swap_tool_catalog(app, danger_categories())
    run_id = s(json_body(await client.post("/chat", json={"prompt": "delete it"}))["run_id"])
    run = await await_parked(app, run_id)
    call_id = parked_turn(run).requests.approvals[0].tool_call_id
    if once:
        parked_turn(run).requests.metadata[call_id] = {ONCE_KEY: "Reads a private chat."}
    return run_id, call_id, run.conversation_id


def _decision(call_id: str, **extra: object) -> dict[str, object]:
    return {"decisions": [{"tool_call_id": call_id, "approved": True, **extra}]}


async def _as_token(
    client: httpx2.AsyncClient, token: dict[str, str], run_id: str, body: dict[str, object]
) -> httpx2.Response:
    session = dict(client.cookies)
    client.cookies.clear()
    try:
        return await client.post(_ROUTE.format(run_id=run_id), json=body, headers=token)
    finally:
        client.cookies.update(session)


@pytest.mark.parametrize(
    ("once", "extra"),
    [(True, {}), (False, {"override_args": {"name": "something else"}})],
    ids=["once-only", "replaced-arguments"],
)
async def test_an_api_token_cannot_approve_it(
    monkeypatch: pytest.MonkeyPatch, once: bool, extra: dict[str, object]
):
    install_sensitive_tool(monkeypatch)
    async with client_app(auth_enabled=True, passphrase=None) as (client, app):
        token = await _operator_and_token(client)
        run_id, call_id, _ = await _park(client, app, once=once)

        refused = await _as_token(client, token, run_id, _decision(call_id, **extra))

        assert refused.status_code == 403
        status = json_body(await client.get(f"/runs/{run_id}"))
        assert status["status"] == "awaiting_input"


async def test_an_api_token_may_approve_an_ordinary_call(monkeypatch: pytest.MonkeyPatch):
    install_sensitive_tool(monkeypatch)
    async with client_app(auth_enabled=True, passphrase=None) as (client, app):
        token = await _operator_and_token(client)
        run_id, call_id, _ = await _park(client, app)

        resp = await _as_token(client, token, run_id, _decision(call_id))

        assert resp.status_code == 202


async def test_the_operator_approves_a_once_only_call_and_no_grant_is_left(
    monkeypatch: pytest.MonkeyPatch,
):
    install_sensitive_tool(monkeypatch)
    async with client_app(auth_enabled=True, passphrase=None) as (client, app):
        _ = await _operator_and_token(client)
        run_id, call_id, conversation_id = await _park(client, app, once=True)

        resp = await client.post(
            _ROUTE.format(run_id=run_id), json=_decision(call_id, scope="conversation")
        )

        assert resp.status_code == 202
        assert json_body(resp)["granted"] == []
        grants = json_list(await client.get(f"/conversations/{conversation_id}/grants"))
        assert grants == []
