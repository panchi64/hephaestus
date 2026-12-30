"""Suite-wide defaults that keep tests independent of the host they run on.

Settings are read fresh from the environment on every ``get_settings()`` call, so the
place to pin a test-only default is the environment, before any test imports a module
that reads one.

The patches below are installed at *import* time rather than from a fixture: their
targets are module-level names, and this file is imported before any test module is
collected, so patching here reaches every caller, including the ones inside ``app.py``.
"""

from __future__ import annotations

import ipaddress
import os
import socket
import tempfile
from collections.abc import Iterator
from dataclasses import replace
from typing import TYPE_CHECKING
from uuid import uuid4

import pytest
from argon2 import PasswordHasher
from pydantic_ai.models.test import TestModel as _TestModel

import core.crypto
import core.db
import core.host_load
import core.volume

from . import _schema, _volume

if TYPE_CHECKING:
    from pydantic_ai.models import ModelRequestParameters

    from services.egress import EgressPolicy

# The app would otherwise build the guest image and boot machines; the VM tests fake the smol SDK.
_ = os.environ.setdefault("HEPHAESTUS_VM_ENABLED", "false")
# Tests count the routines they make; the built-in ones have their own test.
_ = os.environ.setdefault("HEPHAESTUS_BUILTIN_ROUTINES", "false")

# Every test database otherwise replays the full Alembic chain; see `_schema`.
core.db.init_db = _schema.init_db
# Booted test apps mount a plain directory instead of an encrypted volume; see `_volume`.
core.volume.select_volume = _volume.select_directory_volume
# A machine busy with this suite would otherwise hold back the runs the tests start.
core.host_load.read_host = core.host_load.HostReading

# Every booted test app pays two Argon2id derivations, and the tests check the scheme's
# shape, not its cost, so the work factors drop to Argon2's floor. v1 and v2 stay distinct
# so the keyfile upgrade path still runs.
core.crypto.KDF_V1 = core.crypto.KdfParams(time_cost=1, memory_cost=8, parallelism=1)
core.crypto.KDF_V2 = core.crypto.KdfParams(time_cost=1, memory_cost=16, parallelism=1)
core.crypto.PASSWORD_HASHER = PasswordHasher(time_cost=1, memory_cost=8, parallelism=1)

# Tests name hosts that don't exist (`http://x/v1`), and a resolver that asks the local
# network about a one-word name takes seconds to say so.
_getaddrinfo = socket.getaddrinfo


def _resolve_only_this_machine(
    host: bytes | str | None,
    port: bytes | str | int | None,
    family: int = 0,
    type: int = 0,
    proto: int = 0,
    flags: int = 0,
):
    name = host.decode() if isinstance(host, bytes) else host
    if name and name != "localhost":
        try:
            _ = ipaddress.ip_address(name.partition("%")[0])
        except ValueError:
            raise socket.gaierror(socket.EAI_NONAME, f"tests resolve no names: {name}") from None
    return _getaddrinfo(host, port, family, type, proto, flags)


socket.getaddrinfo = _resolve_only_this_machine

# `TestModel` calls every tool by default, and the placeholder it would pass `run_code` is
# not a program, so the turn would die. An explicit `call_tools=[...]` list is untouched.
_customize = _TestModel.customize_request_parameters


def _call_everything_but_scripts(
    self: _TestModel, model_request_parameters: ModelRequestParameters
) -> ModelRequestParameters:
    params = _customize(self, model_request_parameters)
    if self.call_tools != "all":
        return params
    tools = [tool for tool in params.function_tools if tool.name != "run_code"]
    return replace(params, function_tools=tools)


_TestModel.customize_request_parameters = _call_everything_but_scripts


def pytest_configure() -> None:
    """Every app boot pushes the features' declarations (tool classes, run kinds, service
    keys) into core's process-wide tables; a test driving one service without booting an
    app needs them too."""
    from harness.discovery import discover_manifests  # after the patches above

    _ = discover_manifests()


@pytest.fixture(autouse=True)
def _own_temp_dir() -> Iterator[None]:
    """An unlocked workspace points the process's temp files into its volume and points
    them back when it locks. A test that dies before its app shuts down would leave every
    later test on the worker writing into a deleted folder."""
    yield
    tempfile.tempdir = None


@pytest.fixture(autouse=True)
def _own_git_records(tmp_path_factory: pytest.TempPathFactory) -> None:
    """A workspace that shuts down leaves the process trusting no repository until the next
    one opens, so a test that ends that way would fail every later git test on the worker."""
    from services.projects.own_git import OWN_GITS  # after the patches above

    OWN_GITS.persist_at(tmp_path_factory.getbasetemp() / "own-gits" / f"{uuid4().hex}.json")


def egress_policy(domains: tuple[str, ...] = ("pypi.org",)) -> EgressPolicy:
    """A real :class:`~services.egress.EgressPolicy` over a throwaway database."""
    from core.db import init_db, make_engine  # after the patches above
    from services.egress import EgressPolicy

    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    return EgressPolicy(engine, domains)
