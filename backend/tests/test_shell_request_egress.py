"""`shell_request_egress`: widening what the conversation's VM may reach."""

from __future__ import annotations

from collections.abc import Iterable
from inspect import isawaitable

import pytest
from pydantic_ai import ModelRetry, RunContext, ToolDefinition
from pydantic_ai.exceptions import ToolFailed
from pydantic_ai.models.test import TestModel
from pydantic_ai.usage import RunUsage

from core.container import ServiceContainer
from core.exceptions import InvalidInputError
from runs import Run, RunStream
from services.egress import EgressPolicy
from tools import RunDeps
from tools.shell import ShellCategory, request_egress


class FakeEgressPolicy:
    """Records grants; the seeded entry stands in for the installation-wide list."""

    def __init__(self, *, reject: bool = False) -> None:
        self.granted: list[tuple[str, list[str]]] = []
        self.allowed: set[str] = {"pypi.org"}
        self.reject: bool = reject

    async def allow(self, key: str, domains: Iterable[str]) -> frozenset[str]:
        if self.reject:
            raise InvalidInputError("not a domain")
        self.granted.append((key, list(domains)))
        self.allowed |= set(domains)
        return frozenset(self.allowed)

    async def allowed_for(self, _key: str) -> frozenset[str]:
        return frozenset(self.allowed)


def _ctx(policy: FakeEgressPolicy | None, *, delegated: bool = False) -> RunContext[RunDeps]:
    caps = ServiceContainer()
    if policy is not None:
        caps.add(policy, as_type=EgressPolicy)
    run = Run(id="t", kind="chat", owner_id="operator", stream=RunStream())
    deps = RunDeps(
        run=run,
        owner_id="operator",
        caps=caps,
        conversation_id="conv-1",
        delegated_approved=delegated,
    )
    return RunContext(deps=deps, model=TestModel(), usage=RunUsage())


async def test_it_records_and_returns_the_domains():
    policy = FakeEgressPolicy()
    result = await request_egress(_ctx(policy), ["example.com"], "fetch the docs")

    assert policy.granted == [("conv-1", ["example.com"])]
    assert result["allowed"] == ["example.com", "pypi.org"]


async def test_it_fails_as_unavailable_without_a_policy():
    with pytest.raises(ToolFailed, match=r"error\[unavailable\].*allowlist"):
        _ = await request_egress(_ctx(None), ["example.com"], "fetch the docs")


async def test_a_malformed_domain_is_handed_back_to_fix():
    with pytest.raises(ModelRetry, match="domain"):
        _ = await request_egress(_ctx(FakeEgressPolicy(reject=True)), ["not a host"], "x")


async def test_it_asks_and_is_withheld_inside_a_delegation():
    """A child run cannot park a call, so the tool that asks is not offered there."""
    tool = ShellCategory().tools["request_egress"]
    assert tool.requires_approval
    prepare = tool.prepare
    assert prepare is not None

    async def prepared(ctx: RunContext[RunDeps]) -> ToolDefinition | None:
        result = prepare(ctx, tool.tool_def)
        return await result if isawaitable(result) else result

    assert await prepared(_ctx(None, delegated=True)) is None
    assert await prepared(_ctx(None)) == tool.tool_def
