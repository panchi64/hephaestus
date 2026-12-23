"""What is remembered for a thread goes when the thread is deleted."""

from __future__ import annotations

import asyncio
import subprocess
from collections.abc import Callable
from pathlib import Path

from harness.manifests.conversation_teardown import MANIFEST
from routes.deps import OPERATOR_ID, app_state
from services.home.git_watch import NestedRepoGuard, Quarantined
from services.vm.egress import EgressGate, UploadGrants

from ._helpers import client_app


async def _until(predicate: Callable[[], object], timeout: float = 10.0) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.05)


def _nest(root: Path) -> Path:
    vendor = root / "vendor"
    vendor.mkdir()
    _ = subprocess.run(["git", "init", "-q"], cwd=vendor, check=True, capture_output=True)
    return vendor / ".git"


async def test_the_git_guard_forgets_a_deleted_thread_and_the_agents_keyed_under_it(
    tmp_path: Path,
):
    heard: list[Quarantined] = []

    async def notify(moved: Quarantined) -> None:
        heard.append(moved)

    guard = NestedRepoGuard(tmp_path / "quarantine", notify, debounce_ms=50)
    roots: dict[str, Path] = {}
    for key in ("gone/agent", "stays"):
        root = (tmp_path / key.replace("/", "-")).resolve()
        root.mkdir()
        roots[key] = root
        guard.watch(key, [root])
    try:
        await asyncio.sleep(0.3)
        nested = {key: _nest(root) for key, root in roots.items()}
        await _until(lambda: len(heard) == 2)
        for key, at in nested.items():
            assert await guard.keep(key, at) is not None

        await guard.threads_deleted("operator", ["gone"], frozenset())

        assert not guard.is_kept("gone/agent", nested["gone/agent"])
        assert guard.drain("gone/agent") == []
        assert guard.is_kept("stays", nested["stays"])
        assert len(guard.drain("stays")) == 1
    finally:
        await guard.stop()


async def test_the_egress_gate_forgets_that_a_deleted_thread_left_full():
    gate = EgressGate(UploadGrants())
    gate.leave_full("gone")
    gate.leave_full("stays")

    await gate.threads_deleted("operator", ["gone"], frozenset())

    assert gate.below_full == {"stays"}


def test_the_teardown_is_built_after_what_it_tells():
    assert "git-watch" in MANIFEST.after


async def test_deleting_a_thread_tells_the_gate_only_once_its_machine_is_gone():
    async with client_app() as (client, app):
        state = app_state(app)
        thread = await state.conversations.create_conversation(OPERATOR_ID, title="doomed")
        gate = state.capabilities.get(EgressGate)
        gate.leave_full(thread)
        capped_at_purge: list[bool] = []

        class _Machines:
            async def purge(self, key: str) -> None:
                capped_at_purge.append(key in gate.below_full)

        state.conversation_teardown.machines = _Machines()

        assert (await client.delete(f"/conversations/{thread}")).status_code == 204

        assert capped_at_purge == [True]
        assert thread not in gate.below_full
