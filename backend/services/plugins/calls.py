"""Helpers shared by the agent's plugin tools and the HTTP bridge."""

from __future__ import annotations

from jsonschema import Draft202012Validator
from jsonschema.protocols import Validator
from pydantic import JsonValue

from .manifest import PluginManifest, PluginTool
from .secrets import PluginSecretStore, SecretValue


def argument_problem(tool: PluginTool, args: JsonValue) -> str | None:
    """The first way ``args`` breaks the tool's schema, in a stable order; None if none."""
    return _first_problem(Draft202012Validator(tool.parameters), args)


def _first_problem(validator: Validator, args: JsonValue) -> str | None:
    errors = sorted(validator.iter_errors(args), key=str)
    return errors[0].message if errors else None


async def plugin_secrets(
    secrets: PluginSecretStore, owner_id: str, plugin_id: str, manifest: PluginManifest
) -> dict[str, SecretValue]:
    """The operator's values for the secrets ``manifest`` declares."""
    values = await secrets.secret_values(owner_id, plugin_id)
    return {name: value for name, value in values.items() if name in manifest.secrets}
