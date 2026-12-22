"""Home overview aggregate: real counts + backend-decided capability health."""

from __future__ import annotations

import pytest
from pydantic import JsonValue

from core.config import get_settings
from routes.deps import app_state
from services.capabilities import search_detail
from services.searxng import SearxngState

from ._helpers import client_app
from ._json import arr, json_body, obj, s


def _capabilities(body: dict[str, JsonValue]) -> dict[str, dict[str, JsonValue]]:
    return {s(obj(c)["key"]): obj(c) for c in arr(body["capabilities"])}


async def test_overview_empty_workspace():
    """A fresh workspace: no endpoints/roles/conversations/memories. The chat model
    capability is unconfigured (critical alert), embeddings degrade to keyword, and
    the sandbox is absent in tests — all reported, none fabricated. The resolved
    model itself is not reported here — it's the top-bar picker's live selection."""
    async with client_app() as (client, _app):
        resp = await client.get("/overview")
        assert resp.status_code == 200
        body = json_body(resp)

    assert "main_model" not in body
    assert "main_provider" not in body
    assert "context_window" not in body
    assert body["endpoint_count"] == 0
    assert body["conversation_count"] == 0
    assert body["memory_count"] == 0
    assert body["active_run_count"] == 0

    caps = _capabilities(body)
    assert caps["chat_model"]["status"] == "alert"
    assert caps["chat_model"]["critical"] is True
    assert caps["chat_model"]["detail"] == "no endpoint configured"
    assert caps["chat_model"]["remediation_section"] == "models"
    assert caps["embeddings"]["status"] == "warn"
    assert "decision_model" not in caps
    assert caps["sandbox"]["status"] == "warn"
    assert caps["sandbox"]["detail"] == "disabled"
    # Web search is managed (SearXNG in the services VM); with no VM in tests it degrades
    # to warn, and the VM is what needs fixing.
    assert caps["web_search"]["status"] == "warn"
    assert caps["web_search"]["detail"] == "VM not ready — disabled"
    assert caps["web_search"]["remediation_section"] == "platform-vm"


async def test_overview_web_search_nominal_once_a_provider_is_enabled():
    async with client_app() as (client, app):
        _ = await app_state(app).search.create_provider(
            "operator", name="searx", base_url="http://searx.local", enabled=True
        )
        body = json_body(await client.get("/overview"))

    web = _capabilities(body)["web_search"]
    assert web["status"] == "nominal"
    assert web["detail"] == "SearXNG configured"


@pytest.mark.parametrize(
    ("offline", "provider", "vm_ready", "managed", "detail"),
    [
        (True, True, True, "ready", "offline mode — paused"),
        (False, True, False, "off", "SearXNG configured"),
        (False, False, True, "ready", "SearXNG (managed)"),
        (False, False, False, "starting", "VM not ready — disabled"),
        (False, False, True, "waiting_vm", "starting"),
        (False, False, True, "starting", "starting"),
        (False, False, True, "slow", "slow to start — still waiting"),
        (False, False, True, "crashed", "crashed on start — see backend log"),
        (False, False, True, "failed", "could not start — see backend log"),
        (False, False, True, "off", "turned off"),
    ],
)
def test_search_detail_names_the_managed_state(
    offline: bool, provider: bool, vm_ready: bool, managed: SearxngState, detail: str
):
    got = search_detail(
        offline=offline, provider_enabled=provider, vm_ready=vm_ready, managed=managed
    )
    assert got == detail


@pytest.mark.parametrize(
    ("provider", "managed", "detail"),
    [
        (False, "ready", "SearXNG (managed) · not answering: bing, mojeek"),
        (True, "off", "SearXNG configured · not answering: bing, mojeek"),
        (False, "starting", "starting"),
    ],
)
def test_search_detail_names_engines_that_are_not_answering(
    provider: bool, managed: SearxngState, detail: str
):
    got = search_detail(
        offline=False,
        provider_enabled=provider,
        vm_ready=True,
        managed=managed,
        trouble=("bing", "mojeek"),
    )
    assert got == detail


async def test_overview_chat_model_nominal_with_a_tool_calling_endpoint():
    """A native-tool-calling endpoint is the precondition for chat — no `main`
    role binding required (the picker chooses the live model)."""
    async with client_app() as (client, app):
        _ = await app_state(app).models.create_endpoint(
            "operator",
            name="Local",
            base_url="http://localhost:1234/v1",
            model="qwen2.5-32b",
            context_window=32768,
            native_tools=True,
        )
        resp = await client.get("/overview")
        assert resp.status_code == 200
        body = json_body(resp)

    assert body["endpoint_count"] == 1
    chat = _capabilities(body)["chat_model"]
    assert chat["status"] == "nominal"
    assert chat["detail"] == "1 endpoint"


async def test_overview_chat_model_alert_when_no_endpoint_is_tool_calling():
    """Endpoints exist but none drive tools — chat can't run, so the capability is
    a critical alert distinct from the no-provider-at-all case."""
    async with client_app() as (client, app):
        _ = await app_state(app).models.create_endpoint(
            "operator",
            name="Embed-only",
            base_url="http://localhost:1234/v1",
            model="nomic-embed",
            native_tools=False,
        )
        body = json_body(await client.get("/overview"))

    assert body["endpoint_count"] == 1
    chat = _capabilities(body)["chat_model"]
    assert chat["status"] == "alert"
    assert chat["critical"] is True
    assert chat["detail"] == "no tool-calling endpoint"


async def test_overview_chat_model_alert_when_only_endpoint_is_disabled():
    """Disabling the sole chat endpoint flips the critical capability to alert — a
    disabled endpoint is skipped by resolution, so it can't back chat."""
    async with client_app() as (client, app):
        models = app_state(app).models
        ep = await models.create_endpoint(
            "operator",
            name="Local",
            base_url="http://localhost:1234/v1",
            model="qwen2.5-32b",
            native_tools=True,
        )
        _ = await models.update_endpoint("operator", ep.id, enabled=False)
        body = json_body(await client.get("/overview"))

    chat = _capabilities(body)["chat_model"]
    assert chat["status"] == "alert"
    assert chat["critical"] is True
    assert chat["detail"] == "all tool-calling endpoints disabled"


async def test_overview_counts_memories_and_conversations():
    async with client_app() as (client, app):
        memory = app_state(app).memory
        _ = await memory.remember("operator", "the operator prefers dark mode")
        _ = await memory.remember("operator", "the operator's name is Frank")
        conversations = app_state(app).conversations
        _ = await conversations.create_conversation("operator")
        _ = await conversations.create_conversation("operator")
        _ = await conversations.create_conversation("operator")
        resp = await client.get("/overview")
        body = json_body(resp)

    assert body["memory_count"] == 2
    assert body["conversation_count"] == 3


async def test_overview_omits_notification_channel_rows_when_none_are_wired():
    """The rows are derived from the channels that actually exist, never fabricated. The
    app wires both by default, so this drops them to prove the rows follow the channels
    rather than being hard-coded into the aggregate."""
    async with client_app() as (client, app):
        app_state(app).notifications.channels = []
        body = json_body(await client.get("/overview"))
    caps = _capabilities(body)
    assert "email" not in caps
    assert "push" not in caps


async def test_overview_reports_unconfigured_notification_channels_as_off():
    """Email and push are how an unattended approval request and a reminder reach the
    operator when the app isn't open, so whether they're configured is observable —
    and neither is critical, since losing one degrades to in-app only. Both are wired by
    the app itself; a fresh workspace simply has no mailbox and no endpoint yet."""
    async with client_app() as (client, _app):
        body = json_body(await client.get("/overview"))

    caps = _capabilities(body)
    assert caps["email"]["status"] == "off"
    assert caps["email"]["detail"] == "no mail account — in-app only"
    assert caps["email"]["critical"] is False
    assert caps["email"]["remediation_section"] is None
    assert caps["push"]["status"] == "off"
    assert caps["push"]["detail"] == "no endpoint — in-app only"
    assert caps["push"]["critical"] is False


def _cap(
    key: str,
    label: str,
    status: str,
    detail: str,
    *,
    critical: bool = False,
    section: str | None = None,
) -> dict[str, JsonValue]:
    return {
        "key": key,
        "label": label,
        "status": status,
        "detail": detail,
        "critical": critical,
        "remediation_section": section,
    }


async def test_overview_body_is_pinned():
    """The whole response for a one-endpoint workspace, field for field and in order — the
    capability rows are shared with the Health page, so a change to them must be deliberate."""
    async with client_app() as (client, app):
        _ = await app_state(app).models.create_endpoint(
            "operator", name="Local", base_url="http://localhost:1234/v1", native_tools=True
        )
        body = json_body(await client.get("/overview"))

    assert body == {
        "version": get_settings().version,
        "endpoint_count": 1,
        "conversation_count": 0,
        "memory_count": 0,
        "active_run_count": 0,
        "capabilities": [
            _cap("chat_model", "Chat model", "nominal", "1 endpoint", critical=True),
            _cap(
                "embeddings",
                "Search & memory model",
                "warn",
                "keyword-only recall",
                section="models",
            ),
            _cap("sandbox", "Code sandbox", "warn", "disabled"),
            _cap(
                "web_search",
                "Web search",
                "warn",
                "VM not ready — disabled",
                section="platform-vm",
            ),
            _cap(
                "web_fetch",
                "Web fetch",
                "warn",
                "VM not ready — unavailable",
                section="platform-vm",
            ),
            _cap("push", "Push alerts", "off", "no endpoint — in-app only"),
            _cap("messaging", "Messaging channels", "off", "none linked", section="discord"),
            _cap("email", "Email alerts", "off", "no mail account — in-app only"),
        ],
    }
