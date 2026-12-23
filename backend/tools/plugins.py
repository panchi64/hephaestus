"""The `plugins` category: testing the plugins the agent drafts, and the tools published
ones add.

**What an agent writes is a draft**, a folder in ``~/drafts/plugins`` (``services/plugins/
drafts.py``). It runs only through ``plugins_test``, in a VM of its own, reaching only the
hosts this conversation may already reach. The operator reads the draft and publishes it;
only then do its tools join this category, each gated by the class its manifest declares
and reaching only its declared hosts.

A test that would send the operator's secrets asks first: a draft's code is whatever
the agent wrote, and a secret is the operator's authority at its host.
"""

from __future__ import annotations

import asyncio
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import cast, override

from pydantic import JsonValue
from pydantic_ai import AbstractToolset, FunctionToolset, ModelRetry, RunContext, Tool
from pydantic_ai.exceptions import ApprovalRequired
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.toolsets import ToolsetTool, WrapperToolset
from pydantic_core import SchemaValidator, core_schema

from core.diagnostics import render_rejection, render_tool_error
from core.text import elide_middle
from core.untrusted import wrap_untrusted
from services.egress import EgressPolicy
from services.exits import REACH_METADATA_KEY
from services.plugins import (
    PluginError,
    PluginManifest,
    PluginRuntime,
    PluginSecretStore,
    PluginStore,
    PluginTool,
    PluginValidationError,
    SecretValue,
    argument_problem,
    plugin_secrets,
)
from services.plugins.drafts import PluginDrafts
from services.revisions import Bundle
from services.vm import VMError

from .deps import RunDeps
from .describe import registered_tools
from .failures import failed, unavailable, withdrawn
from .plugin_windows import add_window_tools

#: Raised for approval only when a test would send the operator's secrets.
GATED_TOOLS: frozenset[str] = frozenset({"plugins_test"})

_ANY_ARGS = SchemaValidator(core_schema.any_schema())

#: A failure is a ``ToolFailed`` message, which ``tools/spill.py`` never sees, so its error
#: and log are cut here, each to a head and a tail.
_FAILURE_CHARS = 4_000


async def run_plugin_tool(
    runtime: PluginRuntime,
    manifest: PluginManifest,
    files: Bundle,
    tool: PluginTool,
    args: Mapping[str, object],
    hosts: Iterable[str],
    secrets: Mapping[str, SecretValue],
) -> dict[str, object]:
    """Runs one plugin tool in its VM: the untrusted `result` (plus `log` when it wrote
    one) on success; a failure carrying the untrusted error and log otherwise."""
    if not runtime.available:
        raise unavailable(
            "plugins run in a VM, which is not running right now",
            hints=["carry on without this plugin, and tell the operator if the task needs it"],
        )
    try:
        result = await runtime.call(manifest, files, tool, args, hosts=hosts, secret_values=secrets)
    except (PluginError, VMError) as exc:
        raise failed(f"{manifest.name}.{tool.name} did not run", cause=str(exc)) from exc
    source = f"plugin {manifest.name}"
    if not result.ok:
        cause = wrap_untrusted(elide_middle(result.output, _FAILURE_CHARS), source=source)
        if result.log.strip():
            log = wrap_untrusted(elide_middle(result.log, _FAILURE_CHARS), source=source)
            cause = f"{cause}\n{log}"
        raise failed(f"{manifest.name}.{tool.name} failed", cause=cause)
    reply: dict[str, object] = {"result": wrap_untrusted(result.output, source=source)}
    if result.log.strip():
        reply["log"] = wrap_untrusted(result.log, source=source)
    return reply


def plugins_toolset() -> AbstractToolset[RunDeps]:
    toolset = FunctionToolset[RunDeps]()

    @toolset.tool
    async def test(
        ctx: RunContext[RunDeps], name: str, tool: str, args: dict[str, object] | None = None
    ) -> dict[str, object]:
        """Runs one of a plugin's tools, from its draft in `~/drafts/plugins/<name>` when
        there is one, else from the published version, and returns its `result` and any
        `log` output. A tool that errors fails the call, with its error and log.

        Use it to check a draft before telling the operator it works. The run reaches
        only the hosts the plugin declares that this conversation may also reach, so a
        host missing from either list fails here; ask for the conversation's side with
        `shell_request_egress`. A test that would send the operator's secrets asks them
        first.

        Args:
            name: The plugin's name.
            tool: The tool's name within the plugin, as `plugin.yaml` declares it.
            args: The tool's arguments, as its `parameters` schema describes them.
        """
        deps = ctx.deps
        store = deps.caps.get_optional(PluginStore)
        runtime = deps.caps.get_optional(PluginRuntime)
        secret_store = deps.caps.get_optional(PluginSecretStore)
        if store is None or runtime is None or secret_store is None:
            raise unavailable("plugins cannot be tested in this deployment")
        clean = name.strip().lower()
        view = await store.get_by_name(deps.owner_id, clean)
        drafts = deps.caps.get_optional(PluginDrafts)
        try:
            drafted = await asyncio.to_thread(drafts.find, clean) if drafts else None
        except PluginValidationError as exc:
            raise ModelRetry(render_rejection("the draft", exc)) from None
        if drafted is not None:
            manifest, files = drafted
        elif view is not None and view.active is not None:
            manifest = view.active
            files = await store.files(deps.owner_id, view.id, "active")
        else:
            raise _no_such_plugin(name)
        chosen = manifest.tool(tool)
        if chosen is None:
            raise ModelRetry(
                render_tool_error(
                    f"{manifest.name} has no tool {tool!r}",
                    hints=[f"its tools: {', '.join(t.name for t in manifest.tools)}"],
                )
            )
        secrets = (
            await plugin_secrets(secret_store, deps.owner_id, view.id, manifest)
            if view is not None
            else {}
        )
        if secrets and not ctx.tool_call_approved:
            raise ApprovalRequired()
        policy = deps.caps.get_optional(EgressPolicy)
        reachable: frozenset[str] = (
            await policy.allowed_for(deps.scratch_key) if policy else frozenset()
        )
        hosts = [host for host in manifest.egress if host in reachable]
        return await run_plugin_tool(runtime, manifest, files, chosen, args or {}, hosts, secrets)

    add_window_tools(toolset)
    return PluginsToolset(toolset)


@dataclass(frozen=True)
class _Route:
    plugin_id: str
    manifest: PluginManifest
    files: Bundle
    tool: PluginTool


class PluginsToolset(WrapperToolset[RunDeps]):
    """The `plugins` category: testing drafts, and every published plugin's tools as
    ``plugins_<plugin>_<tool>``. Published tools are read once per turn, so a plugin
    published mid-turn is offered from the next one."""

    def __init__(self, wrapped: AbstractToolset[RunDeps]) -> None:
        super().__init__(wrapped)
        self._routes: dict[str, _Route] | None = None

    @property
    @override
    def id(self) -> str:
        return "plugins"

    @property
    def tools(self) -> Mapping[str, Tool[RunDeps]]:
        """The static registry the settings catalog enumerates."""
        return registered_tools(self.wrapped)

    # Every turn's stack holds the same registered instance, so the routes live on a per-run copy.
    @override
    async def for_run(self, ctx: RunContext[RunDeps]) -> PluginsToolset:
        return PluginsToolset(await self.wrapped.for_run(ctx))

    @override
    async def get_tools(self, ctx: RunContext[RunDeps]) -> dict[str, ToolsetTool[RunDeps]]:
        tools = await super().get_tools(ctx)
        for name, route in (await self._compose(ctx)).items():
            tools[name] = ToolsetTool(
                toolset=self,
                tool_def=ToolDefinition(
                    name=name,
                    description=f"{route.manifest.name}: {route.tool.description}",
                    parameters_json_schema=route.tool.parameters,
                    metadata={REACH_METADATA_KEY: route.tool.reach.value},
                ),
                max_retries=ctx.max_retries,
                args_validator=_ANY_ARGS,
            )
        return tools

    @override
    async def call_tool(
        self,
        name: str,
        tool_args: dict[str, JsonValue],
        ctx: RunContext[RunDeps],
        tool: ToolsetTool[RunDeps],
    ) -> object:
        route = (self._routes or {}).get(name)
        if route is None:
            return cast(object, await super().call_tool(name, tool_args, ctx, tool))
        store = ctx.deps.caps.get_optional(PluginStore)
        runtime = ctx.deps.caps.get_optional(PluginRuntime)
        if store is None or runtime is None:
            raise withdrawn(name)
        problem = argument_problem(route.tool, tool_args)
        if problem is not None:
            raise ModelRetry(
                render_tool_error(
                    f"those arguments do not fit `{name}`",
                    cause=problem,
                    hints=["call it again with arguments that match its schema"],
                )
            )
        secret_store = ctx.deps.caps.get_optional(PluginSecretStore)
        if secret_store is None:
            raise withdrawn(name)
        secrets = await plugin_secrets(
            secret_store, ctx.deps.owner_id, route.plugin_id, route.manifest
        )
        return await run_plugin_tool(
            runtime,
            route.manifest,
            route.files,
            route.tool,
            tool_args,
            route.manifest.egress,
            secrets,
        )

    async def _compose(self, ctx: RunContext[RunDeps]) -> dict[str, _Route]:
        if self._routes is not None:
            return self._routes
        store = ctx.deps.caps.get_optional(PluginStore)
        runtime = ctx.deps.caps.get_optional(PluginRuntime)
        routes: dict[str, _Route] = {}
        if store is not None and runtime is not None and runtime.available:
            for view, files in await store.published(ctx.deps.owner_id):
                if view.active is not None:
                    for tool in view.active.tools:
                        name = f"{view.name}_{tool.name}"
                        routes[name] = _Route(view.id, view.active, files, tool)
        self._routes = routes
        return routes


def _no_such_plugin(name: str) -> ModelRetry:
    return ModelRetry(
        render_tool_error(
            f"there is no plugin called {name!r}, drafted or published",
            hints=[
                "a draft is a folder in ~/drafts/plugins; `platform_search` over the "
                + "`plugins` source lists the published ones"
            ],
        )
    )
