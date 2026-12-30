"""One smol machine per conversation, booted from the guest image on its first command.

A machine mounts the conversation's home live: its scratch, its projects (read-only unless
the thread may write them) and its worktrees, at the paths the file tools use, so a file a
tool writes on the host is the file the next command sees. Its network is the
conversation's egress allowlist, enforced by smol, and every connection passes the egress
gate (``egress/``); no allowlist, or offline mode, means no network at all.

What a machine mounts is fixed when it boots, so a change of mounts (a lease) or going
online or offline restarts it, which ends the commands it was running. A change to the
allowlist applies in place (``allowlist.py``). A machine left idle is deleted; the host
folders it mounted keep everything it wrote.
"""

from __future__ import annotations

import asyncio
import logging
import re
import time
from collections.abc import AsyncGenerator, Callable, Sequence
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field, replace
from typing import Protocol

import smol
from pydantic_ai_harness.smol_sandbox import SmolSandboxBackend

from core.callbacks import Callbacks
from core.keyed_locks import KeyedLocks
from core.periodic import PeriodicTask

from .allowlist import set_allowlist
from .egress import EgressGate, EgressRules
from .errors import MachineUnavailableError
from .guest import GUEST_ENV, AgentBackend, GuestOwner, account_setup
from .guest_writes import GuestWrites
from .mounts import Layout, lock_commands, plan
from .platform import Platform
from .spec import MachineSpec
from .target import LOCAL

logger = logging.getLogger(__name__)

_SAFE = re.compile(r"[^a-z0-9-]")

#: How long a restart for new access waits for the commands in flight; past it the caller
#: is told to retry rather than held behind the key's lock.
_RESTART_WAIT_S = 60.0
_SETUP_TIMEOUT_S = 30.0


@dataclass
class _Slot:
    spec: MachineSpec
    machine: smol.AsyncMachine
    last_used: float
    busy: int = 0
    #: The idle reap waits until this, leaving ``last_used`` to order eviction.
    kept_until: float = 0.0
    idle: asyncio.Event = field(default_factory=asyncio.Event)
    #: One backend per working directory: each opens its own handle to the machine.
    backends: dict[str, SmolSandboxBackend] = field(default_factory=dict)

    def backend(self, working_dir: str) -> SmolSandboxBackend:
        backend = self.backends.get(working_dir)
        if backend is None:
            backend = AgentBackend(sandbox=self.machine, working_dir=working_dir)
            self.backends[working_dir] = backend
        return backend


class RepositoryGuard(Protocol):
    """What keeps a machine's agent off the operator's repositories
    (``services/home/git_watch.py``)."""

    async def prepare(self, key: str, spec: MachineSpec) -> list[str]:
        """The guest paths to lock before the machine runs any command."""
        ...

    async def ready(self, key: str) -> None:
        """Wait until the machine's folders are watched."""
        ...

    async def settle(self, key: str, spec: MachineSpec) -> None:
        """Deal with what the machine left, once nothing runs in it any more."""
        ...


class ConversationMachines:
    """Each conversation's machine, created on first use and reaped when idle."""

    def __init__(
        self,
        platform: Platform,
        *,
        prefix: str,
        cpus: int,
        memory_mb: int,
        idle_ttl_s: float,
        reap_interval_s: float,
        max_machines: int,
        owner: GuestOwner | None = None,
        gate: EgressGate | None = None,
        writes: GuestWrites | None = None,
    ) -> None:
        self._platform: Platform = platform
        self._owner: GuestOwner = owner or GuestOwner.of_this_process()
        self._gate: EgressGate | None = gate
        self._writes: GuestWrites | None = writes
        self._guard: RepositoryGuard | None = None
        self._prefix: str = prefix
        self._cpus: int = cpus
        self._memory_mb: int = memory_mb
        self._idle_ttl_s: float = idle_ttl_s
        self._max: int = max_machines
        self._slots: dict[str, _Slot] = {}
        self._locks: KeyedLocks[str] = KeyedLocks()
        self._end_hooks: Callbacks[str] = Callbacks("vm end hooks", describe=str)
        self._undeleted: set[str] = set()
        #: What each ended machine mounted, until the guard has checked what it left there.
        self._unsettled: dict[str, MachineSpec] = {}
        self._start_hooks: Callbacks[str, MachineSpec] = Callbacks(
            "vm start hooks", describe=lambda key, _spec: key
        )
        self._reaper: PeriodicTask = PeriodicTask(
            "vm-reaper", interval_s=reap_interval_s, work=self.sweep, logger=logger
        )

    @property
    def platform(self) -> Platform:
        return self._platform

    @property
    def writes(self) -> GuestWrites | None:
        """The log of what processes in the machines wrote."""
        return self._writes

    async def as_root(self, key: str, commands: Sequence[list[str]]) -> bool:
        """Run the platform's own ``commands`` in ``key``'s running machine as root; whether
        there is one and all of them succeeded."""
        machine = self.machine(key)
        if machine is None:
            return False
        for command in commands:
            failure = await _run_setup(machine, command)
            if failure is not None:
                logger.warning("vm: a root step failed in %s: %s", key, failure)
                return False
        return True

    def running(self, key: str) -> bool:
        return key in self._slots

    def machine(self, key: str) -> smol.AsyncMachine | None:
        """The conversation's machine, if it has one; hold it with :meth:`use`."""
        slot = self._slots.get(key)
        return slot.machine if slot is not None else None

    def touch(self, key: str) -> None:
        """Count as activity, so a machine only viewed is not reaped."""
        slot = self._slots.get(key)
        if slot is not None:
            slot.last_used = time.monotonic()

    def keep(self, key: str, seconds: float) -> None:
        """Hold off the idle reap for ``seconds``; eviction for room is unaffected."""
        slot = self._slots.get(key)
        if slot is not None:
            slot.kept_until = max(slot.kept_until, time.monotonic() + seconds)

    def guard_with(self, guard: RepositoryGuard) -> None:
        """Have ``guard`` see every machine before its first command and after its last."""
        self._guard = guard

    def on_end(self, hook: Callable[[str], None]) -> None:
        """Call ``hook`` with the key of every machine that is deleted or restarted."""
        self._end_hooks.add(hook)

    def on_start(self, hook: Callable[[str, MachineSpec], None]) -> None:
        """Call ``hook`` with the key and spec of every machine that boots, after its end
        hooks if it restarted."""
        self._start_hooks.add(hook)

    async def start(self) -> None:
        await self._delete_orphans()
        await self._reaper.start()

    async def stop(self) -> None:
        await self._reaper.stop()
        await self.release_all()

    async def purge(self, key: str) -> None:
        """Delete a deleted conversation's machine and those of the agents it delegated to."""
        for held in list(self._slots):
            if held == key or held.startswith(f"{key}/"):
                await self.release(held)

    async def release_all(self) -> None:
        for key in list(self._slots):
            await self.release(key)

    @asynccontextmanager
    async def use(
        self,
        key: str,
        spec: MachineSpec,
        *,
        working_dir: str,
        rules: EgressRules | None = None,
    ) -> AsyncGenerator[SmolSandboxBackend]:
        """This conversation's machine, booted or brought to match ``spec``, held busy (so
        neither the reaper nor a restart ends it) until the block exits. ``rules`` take
        effect at the egress gate from its next request; without them the machine keeps
        what it had, or, booting, may upload nowhere."""
        slot = await self._acquire(key, spec, rules)
        slot.busy += 1
        slot.idle.clear()
        try:
            yield slot.backend(working_dir)
        finally:
            slot.busy -= 1
            slot.last_used = time.monotonic()
            if slot.busy == 0:
                slot.idle.set()

    async def release(self, key: str) -> None:
        """Delete the conversation's machine, if it has one; its host folders stay."""
        async with self._locks.holding(key):
            slot = self._slots.pop(key, None)
            if slot is not None:
                await self._end(key, slot)

    async def sweep(self, *, idle_for_s: float | None = None) -> None:
        """Delete the machines unused for ``idle_for_s``, or for the usual time. One being
        kept for a preview stays."""
        limit = self._idle_ttl_s if idle_for_s is None else idle_for_s
        for key in list(self._slots):
            # Decided under the key's lock: a command acquiring the machine holds it until
            # the slot is marked busy.
            async with self._locks.holding(key):
                slot = self._slots.get(key)
                if slot is None or slot.busy or not self._expired(slot, limit):
                    continue
                logger.info("vm: reaping idle machine for %s", key)
                del self._slots[key]
                await self._end(key, slot)

    @staticmethod
    def _expired(slot: _Slot, idle_for_s: float) -> bool:
        now = time.monotonic()
        return now - slot.last_used >= idle_for_s and now >= slot.kept_until

    async def _acquire(self, key: str, spec: MachineSpec, rules: EgressRules | None) -> _Slot:
        async with self._locks.holding(key):
            slot = self._slots.get(key)
            if slot is not None and slot.spec != spec and slot.spec.same_but_hosts(spec):
                hosts = spec.allow_hosts or ()
                if await set_allowlist(slot.machine.name, hosts):
                    slot.spec = replace(slot.spec, allow_hosts=hosts)
            if slot is not None and slot.spec == spec:
                slot.last_used = time.monotonic()
                if rules is not None and self._gate is not None:
                    self._gate.update(key, rules)
                return slot
            # Before a restart ends the running machine, which the new spec could not replace.
            layout = await asyncio.to_thread(plan, spec.binds, spec.covers)
            layout.check(online=spec.allow_hosts is not None, name=self._machine_name(key))
            if slot is not None:
                # A restart waits for the commands in flight rather than ending them.
                try:
                    _ = await asyncio.wait_for(slot.idle.wait(), _RESTART_WAIT_S)
                except TimeoutError as exc:
                    raise MachineUnavailableError(
                        "the VM needs a restart for new access but a command is still "
                        + "running in it; wait for it to finish or stop it, then retry"
                    ) from exc
                logger.info("vm: restarting the machine for %s with new mounts or network", key)
                del self._slots[key]
                await self._end(key, slot)
            await self._make_room()
            machine = await self._create(key, spec, layout, rules)
            slot = _Slot(spec=spec, machine=machine, last_used=time.monotonic())
            slot.idle.set()
            self._slots[key] = slot
            self._start_hooks.fire(key, spec)
            if self._guard is not None:
                await self._guard.ready(key)
            return slot

    async def _make_room(self) -> None:
        while len(self._slots) >= self._max:
            # Chosen afresh each round, between awaits: a slot that turned busy while the
            # last machine was being deleted is no longer a candidate.
            idle = [(slot.last_used, key) for key, slot in self._slots.items() if not slot.busy]
            if not idle:
                raise MachineUnavailableError(
                    f"all {self._max} VMs are busy with other conversations; try again shortly"
                )
            _, key = min(idle)
            await self._end(key, self._slots.pop(key))

    def may_still_run(self, key: str) -> bool:
        """Whether ``key``'s last machine ended without a confirmed delete."""
        return key in self._undeleted

    async def _end(self, key: str, slot: _Slot) -> None:
        if self._writes is not None:
            await self._writes.ending(key)
        self._unsettled[key] = slot.spec
        try:
            _ = await slot.machine.delete()
            self._undeleted.discard(key)
            deleted = True
        except smol.SmolError:
            self._undeleted.add(key)
            deleted = False
            logger.warning("vm: could not delete the machine for %s", key, exc_info=True)
        if deleted:
            try:
                await self._settle(key)
            except OSError:
                logger.warning("vm: could not check what %s left", key, exc_info=True)
        if self._writes is not None:
            self._writes.ended(key, deleted=deleted)
        if self._gate is not None:
            await self._gate.close(key)
        self._end_hooks.fire(key)

    async def _settle(self, key: str) -> None:
        """Have the guard check what ``key``'s last machine left. Only once that machine is
        gone: one still running could add to it after the check."""
        spec = self._unsettled.get(key)
        if spec is not None and self._guard is not None:
            await self._guard.settle(key, spec)
        _ = self._unsettled.pop(key, None)

    async def _delete_orphans(self) -> None:
        """Delete this installation's machines a previous process left running."""
        try:
            summaries = await smol.AsyncMachine.list(LOCAL)
        except smol.SmolError:
            logger.warning("vm: could not list machines to clean up", exc_info=True)
            return
        for summary in summaries:
            if summary.name.startswith(self._name_prefix):
                with suppress(smol.SmolError):
                    await smol.AsyncMachine.delete_by_name(summary.name, LOCAL)

    @property
    def _name_prefix(self) -> str:
        """Every conversation machine's name starts so; the services machine's does not."""
        return f"{self._prefix}-c-"

    def _machine_name(self, key: str) -> str:
        return _SAFE.sub("-", f"{self._name_prefix}{key}".lower())[:63]

    async def _create(
        self, key: str, spec: MachineSpec, layout: Layout, rules: EgressRules | None
    ) -> smol.AsyncMachine:
        image = self._platform.require()
        name = self._machine_name(key)
        # A machine left by a process that died keeps the name; it is ours to replace.
        with suppress(smol.SmolError):
            await smol.AsyncMachine.delete_by_name(name, LOCAL)
        resources = smol.ResourceSpec(cpus=self._cpus, memory_mb=self._memory_mb)
        binding: smol.EgressInterceptor | None = None
        if spec.allow_hosts is not None:
            resources.allow_hosts = list(spec.allow_hosts)
            if self._gate is not None:
                binding = await self._gate.open(
                    key, rules or EgressRules(scratch_key=key, allow_hosts=spec.allow_hosts)
                )
        config = smol.MachineConfig(
            name=name,
            image=image,
            mounts=layout.mounts(),
            resources=resources,
            persistent=True,
            workdir="/home/agent",
            env=dict(GUEST_ENV),
            egress_interceptor=binding,
        )
        try:
            machine = await smol.AsyncMachine.create(config, LOCAL)
        except smol.SmolError as exc:
            if self._gate is not None:
                await self._gate.close(key)
            raise MachineUnavailableError(f"the VM did not start: {exc}") from exc
        ca = self._gate.ca_pem if binding is not None and self._gate is not None else None
        try:
            # Settled first, or what the last machine left would be taken for the operator's.
            # It is gone by now: this one has its name.
            await self._settle(key)
            locks = await self._guard.prepare(key, spec) if self._guard is not None else []
        except OSError as exc:
            with suppress(smol.SmolError):
                _ = await machine.delete()
            if self._gate is not None:
                await self._gate.close(key)
            raise MachineUnavailableError(
                f"the VM could not check the git repositories in an added folder: {exc}"
            ) from exc
        for setup, what in (
            (account_setup(self._owner, ca), "the VM's agent account could not be made"),
            (layout.script(), "the VM could not mount the conversation's folders"),
            *(
                (command, "the VM could not protect the git repositories in an added folder")
                for command in lock_commands(locks)
            ),
        ):
            failure = await _run_setup(machine, setup)
            if failure is not None:
                with suppress(smol.SmolError):
                    _ = await machine.delete()
                if self._gate is not None:
                    await self._gate.close(key)
                raise MachineUnavailableError(f"{what}: {failure}")
        if self._writes is not None:
            # Before any command of the agent's runs, so none of its writes go unseen.
            await self._writes.watch(key, machine, spec.binds)
        return machine


async def _run_setup(machine: smol.AsyncMachine, command: list[str]) -> str | None:
    """Run a boot step as root; why it failed, or None."""
    try:
        result = await machine.exec(command, smol.ExecOptions(user="0", timeout=_SETUP_TIMEOUT_S))
    except smol.SmolError as exc:
        return str(exc)
    return (result.stderr.strip() or f"exit {result.exit_code}") if result.exit_code != 0 else None
