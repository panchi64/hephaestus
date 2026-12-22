"""The memoised project maps never outlive a write or a vault lock."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

import pytest
from sqlalchemy import Engine, text
from sqlmodel import Session

from core.db import in_session, init_db, make_engine
from core.vault import Vault
from services.projects import ProjectStore
from services.settings_store import SettingsStore


async def _store(tmp_path: Path) -> tuple[ProjectStore, Vault]:
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    return ProjectStore(engine, vault, SettingsStore(engine)), vault


@pytest.mark.parametrize("method", ["workspace_roots", "slugs"])
async def test_a_write_during_a_fill_is_not_undone_by_it(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, method: str
):
    store, _ = await _store(tmp_path)
    (tmp_path / "late").mkdir()
    pending: list[bool] = [True]

    async def read_then_write[T](engine: Engine, work: Callable[[Session], T]) -> T:
        result = await in_session(engine, work)
        if pending:
            _ = pending.pop()
            _ = await store.create("op", "late", str(tmp_path / "late"))
        return result

    monkeypatch.setattr("services.projects.store.in_session", read_then_write)
    fill = store.workspace_roots if method == "workspace_roots" else store.slugs
    assert await fill("op") == {}

    assert len(await fill("op")) == 1


async def test_a_vault_lock_drops_the_memoised_slugs(tmp_path: Path):
    store, vault = await _store(tmp_path)
    (tmp_path / "app").mkdir()
    created = await store.create("op", "app", str(tmp_path / "app"))
    assert await store.slugs("op") == {created.id: "app"}
    with Session(store.engine) as session:
        # A write that bypasses the store, so only the lock can drop the memo.
        _ = session.connection().execute(text("UPDATE projects SET slug = 'renamed'"))
        session.commit()

    vault.lock()

    assert await store.slugs("op") == {created.id: "renamed"}
