"""Label renames that stopped partway, kept with their account so that a restart doesn't lose them.

Where a service has to make a new label for a rename, the new name is taken by the time it is
tried again. This tells that apart from a name that belongs to another label.
"""

from __future__ import annotations

from pydantic import TypeAdapter
from sqlalchemy import Engine
from sqlmodel import Session

from core.db import in_session
from core.vault import Vault

from ..models import MailAccount

type _Rename = tuple[str, str]

_RENAMES: TypeAdapter[list[_Rename]] = TypeAdapter(list[tuple[str, str]])


class UnfinishedRenames:
    """Each is a label's id and the name it was to get."""

    def __init__(self, engine: Engine, vault: Vault) -> None:
        self._engine: Engine = engine
        self._vault: Vault = vault

    async def has(self, account_id: str, label_id: str, name: str) -> bool:
        def work(session: Session) -> list[_Rename]:
            return self._open(session.get(MailAccount, account_id))

        return (label_id, name) in await in_session(self._engine, work)

    async def add(self, account_id: str, label_id: str, name: str) -> None:
        def work(session: Session) -> None:
            row = session.get(MailAccount, account_id)
            if row is not None and (rename := (label_id, name)) not in (kept := self._open(row)):
                self._store(session, row, [*kept, rename])

        await in_session(self._engine, work)

    async def drop(
        self, account_id: str, *, label_id: str | None = None, name: str | None = None
    ) -> None:
        """Forget the renames of one label, to one name, or both."""

        def dropped(rename: _Rename) -> bool:
            old, new = rename
            return (label_id is None or old == label_id) and (
                name is None or new.casefold() == name.casefold()
            )

        def work(session: Session) -> None:
            row = session.get(MailAccount, account_id)
            if row is not None and (stored := self._open(row)):
                self._store(session, row, [each for each in stored if not dropped(each)])

        await in_session(self._engine, work)

    def _open(self, row: MailAccount | None) -> list[_Rename]:
        if row is None or row.unfinished_renames_enc is None:
            return []
        return _RENAMES.validate_json(self._vault.decrypt_str(row.unfinished_renames_enc))

    def _store(self, session: Session, row: MailAccount, renames: list[_Rename]) -> None:
        sealed = self._vault.encrypt_str(_RENAMES.dump_json(renames).decode()) if renames else None
        row.unfinished_renames_enc = sealed
        session.add(row)
