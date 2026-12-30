"""What goes in a backup: discovered from the models, never listed here (`BACKUP-1`).

An entity declares its own membership with a ``__backup__`` marker (``models/_backup.py``).
This module walks the ``models`` package, collects the marked tables off SQLModel's mapper
registry, and orders them for import: **adding a table to the backup is an edit in that
table's own file**. A table without the marker belongs in ``LEFT_OUT``, with the reason;
``tests/test_backup_tables.py`` fails until it is in one of the two.

The walk imports every ``models.*`` module for the same reason ``migrations/env.py`` does: a
class the process never imported has no mapper, and would silently vanish from exports.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from typing import TYPE_CHECKING, ClassVar, cast

from sqlalchemy import Table
from sqlmodel import SQLModel
from sqlmodel.main import default_registry

from models._backup import BackupSpec
from models._discovery import import_all_models


class BackupModel(SQLModel):
    """The shape every backed-up table shares, for typing only.

    No table inherits it, so ``isinstance``/``issubclass`` against it is always False.
    ``Message`` has no ``owner_id``: read it only on an entity that is not ``part_of`` another.
    """

    __table__: ClassVar[Table]
    id: str
    owner_id: str

    if TYPE_CHECKING:

        def __init__(self, **data: object) -> None:
            super().__init__(**data)


@dataclass(frozen=True)
class BackupEntity:
    """One marked table, paired with what its marker declared."""

    model: type[BackupModel]
    spec: BackupSpec

    @property
    def name(self) -> str:
        """The class name: how rows are keyed inside an export file, so the importer can
        find the table again without depending on section layout."""
        return self.model.__name__


@dataclass(frozen=True)
class LeftOut:
    """Something a backup doesn't carry. ``label`` is how the backup page names it, or None
    where the operator loses nothing they would look for."""

    label: str | None
    reason: str
    tables: tuple[str, ...] = ()


#: What stays behind, in the order the backup page lists it.
LEFT_OUT = (
    LeftOut(
        "the secrets vault",
        "sealed under its own passphrase",
        ("secret_vault_config", "secret_entries"),
    ),
    LeftOut("files in project folders", "the operator's own files on disk"),
    LeftOut(
        "each thread's working files, previews and history",
        "tied to folders and VM state on this host",
        (
            "artifacts",
            "thread_changes",
            "thread_worktrees",
            "workspace_blobs",
            "workspace_snapshots",
        ),
    ),
    LeftOut(
        "messages still queued in a thread",
        "would start work on the restoring host",
        ("conversation_inbox", "conversation_inbox_waiting"),
    ),
    LeftOut(
        "approvals and questions a thread is waiting on",
        "belong to a run on this host",
        ("parked_turns",),
    ),
    LeftOut(
        "folders in the knowledge base",
        "paths on this host, and an index rebuilt from them",
        ("corpus_source", "corpus_chunk"),
    ),
    LeftOut(
        "earlier versions of skills and agents",
        "a backup carries what is current",
        ("revisions",),
    ),
    LeftOut(
        "standing approvals and allowed sites",
        "permission given on one host isn't given on another",
        ("approval_grants", "egress_grants", "write_leases", "thread_folders"),
    ),
    LeftOut(
        "permissions set for external tools",
        "belong to servers and integrations that stay behind",
        ("external_tool_policies",),
    ),
    LeftOut(
        "routines",
        "would run on both hosts",
        ("scheduled_tasks", "task_runs"),
    ),
    LeftOut(
        "plugins and mail accounts",
        "code and sign-ins to set up again on purpose",
        (
            "plugins",
            "plugin_storage",
            "plugin_secrets",
            "mail_accounts",
            "mail_messages",
            "mail_drafts",
            "mail_style_profiles",
        ),
    ),
    LeftOut(
        "linked Discord channels",
        "the bot that answers them stays on this host",
        ("channel_links",),
    ),
    LeftOut(
        "integrations and MCP servers",
        "hold credentials, and commands that run on this host",
        ("integrations", "mcp_servers"),
    ),
    LeftOut(
        "access tokens and service credentials",
        "a token opens this host, and a key is better issued again",
        ("api_tokens", "service_credentials"),
    ),
    LeftOut("notifications", "about things that happened on this host", ("notifications",)),
    LeftOut("usage and trace history", "pruned after a while here too", ("trace_spans",)),
    LeftOut(None, "marks instruction files by their path on this host", ("standing_changes",)),
)


def not_included() -> list[str]:
    """What stays behind, in the operator's words."""
    return [each.label for each in LEFT_OUT if each.label is not None]


def discover_entities() -> list[BackupEntity]:
    """Every table that marked itself for backup, in import order: a section after the ones
    it requires, then the marker's ``order`` (parents before children), then name."""
    import_all_models()
    found: dict[str, BackupEntity] = {}
    for mapper in default_registry.mappers:
        cls = mapper.class_
        # `__dict__`, not `getattr`: a subclass must declare its own membership rather
        # than inherit a parent's section by accident.
        spec = cls.__dict__.get("__backup__")
        if isinstance(spec, BackupSpec):
            found[cls.__name__] = BackupEntity(model=cls, spec=spec)
    rank = {name: at for at, name in enumerate(section_order(e.spec for e in found.values()))}
    return sorted(found.values(), key=lambda e: (rank[e.spec.section], e.spec.order, e.name))


def sections() -> tuple[str, ...]:
    """The operator-facing groups that actually have something behind them, in import order."""
    return tuple(dict.fromkeys(entity.spec.section for entity in discover_entities()))


def section_order(specs: Iterable[BackupSpec]) -> list[str]:
    """Every section after the ones it requires, alphabetical where nothing decides.

    Raises:
        ValueError: a marker requires a section that doesn't exist, or sections require
            each other in a circle, which no import order satisfies.
    """
    requires: dict[str, set[str]] = {}
    for spec in specs:
        requires.setdefault(spec.section, set()).update(spec.requires)
    for name, needed in requires.items():
        if missing := needed - requires.keys():
            raise ValueError(
                f"backup section {name!r} requires {', '.join(sorted(missing))}, "
                + "which no model declares"
            )
    sorter = TopologicalSorter(requires)
    try:
        sorter.prepare()
    except CycleError as exc:
        circle = cast("list[str]", exc.args[1])
        raise ValueError(
            f"backup sections require each other in a circle: {' → '.join(circle)}"
        ) from exc
    order: list[str] = []
    ready: list[str] = []
    while sorter.is_active():
        ready = sorted([*ready, *sorter.get_ready()])
        order.append(ready.pop(0))
        sorter.done(order[-1])
    return order
