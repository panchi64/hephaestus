"""Every column of every backed-up table comes back, unless it is named here as one that doesn't."""

from __future__ import annotations

from datetime import UTC, datetime
from pathlib import Path

from sqlalchemy import JSON
from sqlmodel import Session

from core.db import read_session
from services.backup import BackupEntity, discover_entities
from services.backup.codec import RowCodec
from services.backup.manifest import BackupModel
from services.backup.reader import columns_of

from .test_backup_threads import OWNER, Host, host

#: What a restored row holds instead, by table. ``...`` is a value made up here.
CHANGED: dict[str, dict[str, object]] = {
    "Conversation": {"workspace_key": None},
    # A memory's id names its file on the host it came from.
    "Memory": {"id": ...},
    "Message": {"embedding_enc": None, "embedding_model": None, "embedding_dim": None},
    "SubagentRecord": {
        "run_id": ...,
        "parent_run_id": None,
        "workspace_key": None,
        "delegation_id": None,
        "base_ref": None,
        "filed_status": None,
        "standing_status": None,
    },
}

THREAD, CHILD, MESSAGE = "c1" * 16, "c2" * 16, "d1" * 16

#: Values a made-up one can't stand in for: references, and what the code reads meaning into.
SET: dict[str, dict[str, object]] = {
    "Agent": {"endpoint_id": "ModelEndpoint"},
    "AppSetting": {"key": "chat.some_setting"},
    "CalendarEvent": {"calendar_id": "Calendar", "exdates": ["2026-06-15T09:00:00"]},
    "Conversation": {
        "id": THREAD,
        "project_id": "Project",
        "model_endpoint_id": "ModelEndpoint",
        "permission_level": "plan",
        "parent_id": None,
        "ephemeral": False,
        "active_leaf_id": MESSAGE,
        "context_overhead": {"brief": 12},
    },
    "ConversationPlan": {"conversation_id": THREAD},
    "ConversationTaskList": {"conversation_id": THREAD},
    "Message": {
        "id": MESSAGE,
        "conversation_id": THREAD,
        "parent_id": None,
        "attachment_ids": ["Upload"],
        "compacted_through": MESSAGE,
    },
    "ModelRole": {"endpoint_ids": ["ModelEndpoint"]},
    "SearchProvider": {"engines": ["brave"], "params": {"safe": 1}},
    "SkillFile": {"skill_id": "Skill"},
    "SubagentRecord": {
        "parent_conversation_id": THREAD,
        "root_conversation_id": THREAD,
        "child_conversation_id": CHILD,
        "project_id": "Project",
        "ledger_prompt_message_id": MESSAGE,
        "status": "failed",
    },
    "Upload": {"status": "done"},
}


def _made_up(entity: BackupEntity, on: Host) -> BackupModel:
    """A row with every column set to something its default isn't."""
    values: dict[str, object] = {}
    for column in entity.model.__table__.columns:
        given = SET.get(entity.name, {})
        if column.name in given:
            values[column.name] = given[column.name]
            continue
        assert not isinstance(column.type, JSON), f"give {entity.name}.{column.name} a value in SET"
        sealed = column.name.endswith("_enc") or column.name in entity.spec.sealed
        text = f"{entity.name} {column.name}"
        kind = entity.model.model_fields[column.name].annotation
        if column.name == "id":
            values["id"] = entity.name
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


async def test_every_column_comes_back(tmp_path: Path):
    entities = discover_entities()
    assert set(SET) | set(CHANGED) <= {entity.name for entity in entities}
    async with host(tmp_path, "source") as source, host(tmp_path, "target") as target:
        with Session(source.engine) as session:
            for entity in entities:
                session.add(_made_up(entity, source))
                if entity.name == "Conversation":
                    session.flush()
                    child = _made_up(entity, source)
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
                    where = f"{entity.name}.{name}"
                    if changed.get(name) is ...:
                        assert back[name] and back[name] != value, where
                    else:
                        assert back[name] == changed.get(name, value), where
