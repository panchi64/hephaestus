"""Capability health — what the workspace can do right now, with backend-decided status.

Shared by the home overview and the Health page, so both render the same rows. The
policy for what counts as nominal/degraded/down lives here, not in the frontend.
"""

from __future__ import annotations

import asyncio

from fastapi import Request
from pydantic import BaseModel

from core.health import HealthStatus
from core.settings_sections import SettingsSection
from routes import deps
from routes.deps import OPERATOR_ID
from services.searxng import SearxngState

#: Where an unconfigured notification channel is set up; one absent here has no screen.
_CHANNEL_SECTIONS: dict[str, SettingsSection] = {"messaging": SettingsSection.DISCORD}
#: Managed-search states that resolve on their own.
_SEARCH_PENDING: frozenset[SearxngState] = frozenset({"waiting_vm", "starting", "slow"})

_MANAGED_SEARCH_DETAIL: dict[SearxngState, str] = {
    "off": "turned off",
    "waiting_vm": "starting",
    "starting": "starting",
    "slow": "slow to start — still waiting",
    "crashed": "crashed on start — see backend log",
    "failed": "could not start — see backend log",
    "ready": "SearXNG (managed)",
}


def search_detail(
    *,
    offline: bool,
    provider_enabled: bool,
    vm_ready: bool,
    managed: SearxngState,
    trouble: tuple[str, ...] = (),
) -> str:
    """The web-search row's detail. An enabled provider wins over the managed instance;
    ``trouble`` names the engines that didn't answer the latest search."""
    if offline:
        return "offline mode — paused"
    if provider_enabled:
        detail = "SearXNG configured"
    elif managed != "ready" and not vm_ready:
        return "VM not ready — disabled"
    else:
        detail = _MANAGED_SEARCH_DETAIL[managed]
    if trouble and (provider_enabled or managed == "ready"):
        detail += " · not answering: " + ", ".join(trouble)
    return detail


class Capability(BaseModel):
    """A capability the workspace exposes, with backend-decided health.

    ``status``/``detail`` are rendered verbatim — the frontend does not decide
    what counts as nominal/degraded/down. ``critical`` marks a capability the
    workspace cannot function without (drives the overall-status flag)."""

    # Stable id: "chat_model", "embeddings", "sandbox", "web_search",
    # "web_fetch", or a notification channel's key.
    key: str
    label: str
    status: HealthStatus
    detail: str
    critical: bool = False
    #: Set only when that section has something to fix or set up.
    remediation_section: SettingsSection | None = None


async def build_capabilities(request: Request) -> list[Capability]:
    """Every capability row, in display order: chat model, embeddings, sandbox, web
    search, web fetch, then one row per notification channel."""
    models = deps.models(request)
    roles, endpoints, search_providers = await asyncio.gather(
        models.list_roles(OPERATOR_ID),
        models.list_endpoints(OPERATOR_ID),
        deps.search(request).list_providers(OPERATOR_ID),
    )

    # The chat model is picked live, so chat only needs a usable endpoint; `main`
    # requires native tool-calling, so no other kind counts.
    usable_chat_endpoints = [e for e in endpoints if e.native_tools and e.enabled]
    embedding_configured = bool(roles.get("embedding"))
    machines = deps.machines(request)
    platform = machines.platform if machines is not None else None
    vm = deps.vm(request)
    vm_ready = vm is not None and vm.available
    provider_enabled = any(p.enabled for p in search_providers)
    searxng = deps.searxng(request)
    managed_search_ready = searxng.base_url is not None
    web_search_configured = provider_enabled or managed_search_ready
    # Offline mode stops both web services, so it overrides any VM detail.
    offline_active = deps.offline(request).state().effective_offline

    capabilities: list[Capability] = []
    if usable_chat_endpoints:
        capabilities.append(
            Capability(
                key="chat_model",
                label="Chat model",
                status="nominal",
                detail=f"{len(usable_chat_endpoints)} endpoint"
                + ("s" if len(usable_chat_endpoints) != 1 else ""),
                critical=True,
            )
        )
    else:
        if not endpoints:
            chat_detail = "no endpoint configured"
        elif any(e.native_tools for e in endpoints):
            # Re-enabling a tool-calling endpoint fixes chat, even when a non-tool
            # endpoint happens to be enabled.
            chat_detail = "all tool-calling endpoints disabled"
        else:
            chat_detail = "no tool-calling endpoint"
        capabilities.append(
            Capability(
                key="chat_model",
                label="Chat model",
                status="alert",
                detail=chat_detail,
                critical=True,
                remediation_section=SettingsSection.MODELS,
            )
        )
    # Without embeddings recall is keyword-only: degraded, not down.
    reindexing = deps.embedding_reindexer(request).status().state == "running"
    if embedding_configured and reindexing:
        embedding_detail = "re-indexing…"
    elif embedding_configured:
        embedding_detail = "hybrid recall"
    else:
        embedding_detail = "keyword-only recall"
    capabilities.append(
        Capability(
            key="embeddings",
            label="Search & memory model",
            status="nominal" if embedding_configured else "warn",
            detail=embedding_detail,
            remediation_section=None if embedding_configured else SettingsSection.MODELS,
        )
    )
    # Commands run in each conversation's VM, so they are available once the image is
    # built; absent ⇒ disabled (no host fallback).
    if platform is None:
        sandbox_detail = "disabled"
    elif platform.available:
        sandbox_detail = "a VM per thread"
    elif platform.failure is not None:
        sandbox_detail = "VM unavailable"
    elif platform.image.building:
        sandbox_detail = "VM building image"
    else:
        sandbox_detail = "VM starting"
    capabilities.append(
        Capability(
            key="sandbox",
            label="Code sandbox",
            status="nominal" if platform is not None and platform.available else "warn",
            detail=sandbox_detail,
            remediation_section=SettingsSection.PLATFORM_VM
            if platform is not None and not platform.available and platform.failure is not None
            else None,
        )
    )
    # Web search without a provider or a ready managed instance is degraded, not down.
    search_section: SettingsSection | None = None
    if offline_active:
        search_section = SettingsSection.OFFLINE
    elif not web_search_configured:
        if vm is not None and not vm_ready:
            search_section = SettingsSection.PLATFORM_VM
        elif vm is None or searxng.state not in _SEARCH_PENDING:
            search_section = SettingsSection.WEB_SEARCH
    capabilities.append(
        Capability(
            key="web_search",
            label="Web search",
            status="warn" if offline_active or not web_search_configured else "nominal",
            detail=search_detail(
                offline=offline_active,
                provider_enabled=provider_enabled,
                vm_ready=vm_ready,
                managed=searxng.state,
                trouble=deps.search(request).engine_trouble,
            ),
            remediation_section=search_section,
        )
    )
    # Web fetch is its own row: the VM's headless browser can be down while search is up.
    fetch_available = deps.browser(request).available
    if offline_active:
        fetch_detail = "offline mode — paused"
    elif fetch_available:
        fetch_detail = "VM browser"
    elif not vm_ready:
        fetch_detail = "VM not ready — unavailable"
    else:
        fetch_detail = "not running — unavailable"
    fetch_section: SettingsSection | None = None
    if offline_active:
        fetch_section = SettingsSection.OFFLINE
    elif not fetch_available and vm is not None:
        fetch_section = SettingsSection.PLATFORM_VM
    capabilities.append(
        Capability(
            key="web_fetch",
            label="Web fetch",
            status="nominal" if fetch_available and not offline_active else "warn",
            detail=fetch_detail,
            remediation_section=fetch_section,
        )
    )
    # A notification channel is never critical: losing one degrades to in-app only.
    for channel in await deps.notifications(request).channel_health(OPERATOR_ID):
        capabilities.append(
            Capability(
                key=channel.key,
                label=channel.label,
                status=channel.status,
                detail=channel.detail,
                remediation_section=None
                if channel.configured
                else _CHANNEL_SECTIONS.get(channel.key),
            )
        )
    return capabilities
