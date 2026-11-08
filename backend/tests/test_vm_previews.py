"""A preview's dev server is the agent's: started, checked and stopped as its account."""

from __future__ import annotations

from pathlib import Path

import pytest

from core import net
from services.vm import ConversationMachines
from services.vm.guest import GUEST_USER
from services.vm.machines import Bind, MachineSpec
from services.vm.previews import Previews

from .vm_support import FakeSmol, install_fake_smol, ready_platform

SPEC = MachineSpec(binds=(Bind("/host/a", "/home/agent/session", False),), allow_hosts=None)


async def _previews(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, asked: list[str] | None = None
) -> tuple[Previews, FakeSmol]:
    fake = install_fake_smol(monkeypatch)

    async def ready(url: str, _timeout_s: float) -> bool:
        if asked is not None:
            asked.append(url)
        return True

    monkeypatch.setattr(net, "await_http_ready", ready)
    machines = ConversationMachines(
        await ready_platform(tmp_path),
        prefix="heph-test",
        cpus=1,
        memory_mb=256,
        idle_ttl_s=60.0,
        reap_interval_s=60.0,
        max_machines=2,
    )
    return Previews(machines, startup_timeout_s=1.0), fake


async def test_every_preview_command_runs_as_the_agent(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    previews, fake = await _previews(tmp_path, monkeypatch)

    _ = await previews.start(
        "conv-1", SPEC, working_dir="/home/agent/session", command=["npm", "run", "dev"], port=5173
    )
    await previews.stop("conv-1")

    (machine,) = fake.machines
    preview_opts = machine.options[1:]
    assert preview_opts
    assert all(opts is not None and opts.user == GUEST_USER for opts in preview_opts)


async def test_a_base_placeholder_becomes_the_preview_path(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    asked: list[str] = []
    previews, fake = await _previews(tmp_path, monkeypatch, asked)

    handle = await previews.start(
        "conv-1",
        SPEC,
        working_dir="/home/agent/session",
        command=["npx", "vite", "--base", "{base}"],
        port=5173,
    )

    assert handle.based and handle.command == ("npx", "vite", "--base", handle.path)
    launch = " ".join(" ".join(c) for c in fake.machines[0].commands)
    assert f"PREVIEW_BASE={handle.path}" in launch
    assert asked[-1].endswith(handle.path)
    assert handle.upstream_path("src/main.ts") == f"{handle.path}src/main.ts"
