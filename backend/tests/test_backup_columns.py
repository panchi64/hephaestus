"""Every column of every backed-up table comes back, unless it is named here as one that doesn't."""

from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import JsonValue
from sqlalchemy import JSON
from sqlmodel import Session

from core.db import read_session
from services.backup import BackupEntity, discover_entities
from services.backup.codec import RowCodec
from services.backup.manifest import BackupModel
from services.backup.reader import columns_of

from ._accounted import assert_accounted
from .test_backup_threads import OWNER, Host, host, payload_of, sealed, table

#: What a restored row holds instead, by table. ``...`` is a value made up here.
CHANGED: dict[str, dict[str, object]] = {
    # The importing host works the list's columns out from the messages.
    "Conversation": {"workspace_key": None, "message_count": None, "last_preview_enc": None},
    # A memory's id names its file on the host it came from.
    "Memory": {"id": ..., "embedding_enc": None, "embedding_model": None, "embedding_dim": None},
    "Message": {"embedding_enc": None, "embedding_model": None, "embedding_dim": None},
    "SubagentRecord": {
        "run_id": ...,
        "parent_run_id": None,
        "workspace_key": None,
        "delegation_id": None,
        "base_ref": None,
        "filed_status": None,
        "filed_cause": None,
        "standing_status": None,
    },
}

THREAD, CHILD, MESSAGE = "c1" * 16, "c2" * 16, "d1" * 16


def _id(entity: str) -> str:
    """The id of an entity's made-up row."""
    return hashlib.sha256(entity.encode()).hexdigest()[:32]


#: Values a made-up one can't stand in for: references, and what the code reads meaning into.
SET: dict[str, dict[str, object]] = {
    "Agent": {
        "name": "scout",
        "endpoint_id": _id("ModelEndpoint"),
        "tools_allow_json": '["web"]',
        "tools_deny_json": '["shell"]',
    },
    "AppSetting": {"key": "chat.some_setting"},
    "CalendarEvent": {
        "calendar_id": _id("Calendar"),
        "timezone": "Europe/Madrid",
        "rrule": "FREQ=DAILY",
        "exdates": ["2026-06-15T09:00:00"],
        "remote_exdates": ["2026-06-15T09:00:00"],
    },
    "CalendarOverride": {"event_id": _id("CalendarEvent"), "timezone": "Europe/Madrid"},
    "Conversation": {
        "id": THREAD,
        "project_id": _id("Project"),
        "model_endpoint_id": _id("ModelEndpoint"),
        "permission_level": "plan",
        "parent_id": None,
        "ephemeral": False,
        "active_leaf_id": MESSAGE,
        "context_overhead": {"brief": 12},
    },
    "ConversationPlan": {"conversation_id": THREAD, "plan_enc": '{"title": "Ship"}'},
    "ConversationTaskList": {
        "conversation_id": THREAD,
        "items_enc": '[{"id": "t1", "content": "tag"}]',
    },
    "Message": {
        "id": MESSAGE,
        "conversation_id": THREAD,
        "parent_id": None,
        "blob": '{"parts": [], "kind": "request"}',
        "attachment_ids": [_id("Upload")],
        "compacted_through": MESSAGE,
    },
    "ModelRole": {"endpoint_ids": [_id("ModelEndpoint")]},
    "Project": {"slug": "site", "one_off": False},
    "SearchProvider": {"engines": ["brave"], "params": {"safe": 1}},
    "Skill": {
        "name": "fill-forms",
        "allowed_tools_json": '["Read"]',
        "metadata_json_enc": '{"author": "me"}',
        "extras_json_enc": '{"paths": []}',
    },
    "SkillFile": {"skill_id": _id("Skill"), "relpath": "scripts/fill.py"},
    "SubagentRecord": {
        "parent_conversation_id": THREAD,
        "root_conversation_id": THREAD,
        "child_conversation_id": CHILD,
        "project_id": _id("Project"),
        "ledger_prompt_message_id": MESSAGE,
        "earlier_reports_enc": '["found it"]',
        "status": "failed",
    },
    "Upload": {"status": "done"},
}


def _named(columns: dict[str, dict[str, object]]) -> set[str]:
    """Each column of ``columns`` as ``Entity.column``."""
    return {f"{entity}.{name}" for entity, names in columns.items() for name in names}


def _made_up(entity: BackupEntity, on: Host) -> BackupModel:
    """A row with every column set to something its default isn't."""
    values: dict[str, object] = {}
    for column in entity.model.__table__.columns:
        given = SET.get(entity.name, {})
        sealed = column.name.endswith("_enc") or column.name in entity.spec.sealed
        if column.name in given:
            value = given[column.name]
            if sealed and isinstance(value, str):
                value = on.vault.encrypt_str(value)
            values[column.name] = value
            continue
        assert not isinstance(column.type, JSON), f"give {entity.name}.{column.name} a value in SET"
        text = f"{entity.name} {column.name}"
        kind = entity.model.model_fields[column.name].annotation
        if column.name == "id":
            values["id"] = _id(entity.name)
        elif column.name == "owner_id":
            values["owner_id"] = OWNER
        elif "bytes" in str(kind):
            values[column.name] = on.vault.encrypt_bytes(text.encode())
        elif "datetime" in str(kind):
            values[column.name] = datetime(2024, 2, 3, 4, 5, 6, 789, tzinfo=UTC)
        elif "bool" in str(kind):
            values[column.name] = "default=True" not in repr(entity.model.model_fields[column.name])
        elif "int" in str(kind):
            values[column.name] = 41
        else:
            assert "str" in str(kind), f"{entity.name}.{column.name} is a kind this doesn't know"
            values[column.name] = on.vault.encrypt_str(text) if sealed else text
    return entity.model(**values)


def _stored(entity: BackupEntity, on: Host) -> dict[str, dict[str, object]]:
    """Every column of every row, opened, by id."""
    table = entity.model.__table__
    codec = RowCodec(entity, on.vault)
    with read_session(on.engine) as session:
        names = [column.name for column in table.columns]
        found = session.connection().execute(columns_of(entity, names)).mappings()
        rows: list[dict[str, object]] = [{name: row[name] for name in names} for row in found]
    return {
        str(row["id"]): {**row, **codec.opened({name: row[name] for name in codec.columns})}
        for row in rows
    }


def _fill(on: Host) -> None:
    """One made-up row of every entity, and a sub-agent's thread under the one thread."""
    with Session(on.engine) as session:
        for entity in discover_entities():
            session.add(_made_up(entity, on))
            if entity.name == "Conversation":
                session.flush()
                child = _made_up(entity, on)
                for name, value in (
                    ("id", CHILD),
                    ("parent_id", THREAD),
                    ("ephemeral", True),
                    ("active_leaf_id", None),
                ):
                    setattr(child, name, value)
                session.add(child)
            session.flush()
        session.commit()


async def test_every_column_comes_back(tmp_path: Path):
    entities = discover_entities()
    columns = {f"{e.name}.{column.name}" for e in entities for column in e.model.__table__.columns}
    assert _named(SET) <= columns, "a value set for a column that no longer exists"
    altered: set[str] = set()
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        _fill(source)
        report = await target.restore(await source.export())
        assert not any(report.failed.values())
        assert not report.private_failed

        for entity in entities:
            sent, came = _stored(entity, source), _stored(entity, target)
            changed = CHANGED.get(entity.name, {})
            assert sent, f"{entity.name} was never filled in"
            for row_id, row in sent.items():
                back = came[row_id] if "id" not in changed else next(iter(came.values()))
                for name, value in row.items():
                    if back[name] == value:
                        continue
                    where = f"{entity.name}.{name}"
                    altered.add(where)
                    if name in changed:
                        instead = changed[name]
                        assert back[name] if instead is ... else back[name] == instead, where
    assert_accounted(altered, _named(CHANGED))


#: Values that fit their column and would break whoever reads the row, or name another folder.
UNREADABLE: list[tuple[str, str, JsonValue]] = [
    *(
        # The same folder as the id it copies, on a disk that ignores letter case.
        (entity.name, "id", "AB" * 16)
        for entity in discover_entities()
        if not entity.spec.fresh_ids
    ),
    ("Upload", "id", "../notes"),
    ("Agent", "name", "../scout"),
    ("Agent", "tools_allow_json", "5"),
    ("Agent", "tools_deny_json", "{"),
    ("CalendarEvent", "exdates", 5),
    ("CalendarEvent", "exdates", ["soon"]),
    ("CalendarEvent", "rrule", "FREQ=NEVER"),
    ("CalendarEvent", "timezone", "Mars/Base"),
    ("CalendarEvent", "ends_at", "9999-12-31T23:59:59"),
    ("CalendarOverride", "timezone", "Mars/Base"),
    ("CalendarOverride", "original_start", "9999-12-31T23:59:59"),
    ("CalendarOverride", "original_start", None),
    ("Conversation", "context_overhead", [1]),
    ("ConversationPlan", "plan_enc", "[]"),
    ("ConversationTaskList", "items_enc", "{}"),
    ("Message", "blob", "{}"),
    ("ModelRole", "endpoint_ids", "x"),
    ("Project", "slug", "../site"),
    ("SearchProvider", "engines", [1]),
    ("SearchProvider", "params", []),
    ("Skill", "name", "Fill-Forms"),
    ("Skill", "allowed_tools_json", "5"),
    ("Skill", "metadata_json_enc", "{"),
    ("Skill", "extras_json_enc", "{"),
    ("SkillFile", "relpath", "../fill.py"),
    ("SubagentRecord", "earlier_reports_enc", "5"),
]


@pytest.mark.parametrize(("name", "column", "value"), UNREADABLE)
async def test_a_row_that_could_not_be_read_back_is_refused_alone(
    tmp_path: Path, name: str, column: str, value: JsonValue
):
    [entity] = [each for each in discover_entities() if each.name == name]
    section = entity.spec.section
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        _fill(source)
        payload = payload_of(await source.export())
        row = table(payload, section, name)[0]
        row[column] = value

        report = await target.restore(sealed(payload))

        assert str(row["id"]) not in _stored(entity, target)
        assert report.failed[section] or report.private_failed
        assert report.imported["memories"] == 1
