"""Conversation-scoped tool auto-approval grants over the ``approval_grants`` table.

An "allow for this conversation" approval records a grant; while it is unexpired the
engine auto-approves that tool's deferred calls in the conversation. Grants carry a TTL and
are visible and revocable. Stored in the clear: a grant is policy, not secret content.

A grant covers a tool, never a call once-only by its tool or by its own metadata
(``services/exits.py``). A level's refusal it never overturns. A scheduled task's
``pre_authorized`` list (``plugins/routines/executor.py``) seeds one per tool name.

The ``command_prefix`` column outlived the command-scoped grants of the shell, which no
longer asks; every row this module writes leaves it empty, and a row that names one
covers nothing.

Expiry is compared in Python after normalizing to UTC, because SQLite may drop tzinfo.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlalchemy import Engine, delete
from sqlmodel import Session, col, select

from core.db import in_session, upsert
from core.serde import as_utc
from models._fields import new_id, utcnow
from models.approval_grant import ApprovalGrant
from services.exits import is_once, once_reason
from services.permissions import OPERATOR_ONLY_TOOLS

#: Tools no grant may cover, each with why it asks every time. A grant approves a tool
#: name only, so one on the egress request would cover every domain (the egress policy
#: remembers approved domains instead), one on a hook or a kept repository would cover
#: every script or place after it, one on mail or the vault every recipient or secret, and
#: one on a plan approval would let the agent raise its own level. Both grant writers
#: consult it, and :func:`covered_by_grant` ignores any row on one.
_ONCE_ONLY_REASONS: dict[str, str] = {
    "shell_request_egress": "each new host is approved on its own",
    "project_keep_repository": "each repository is kept on its own",
    "project_set_hook": "each hook is approved on its own",
    "mail_send": "each email goes out only with your yes",
    "vault_get": "each secret is handed over only with your yes",
} | {name: "only you approve a plan" for name in OPERATOR_ONLY_TOOLS}
ONCE_ONLY_TOOLS = frozenset(_ONCE_ONLY_REASONS)


#: Metadata on a call whose approval covers that call's own subject only (a write lease on
#: one place), with why. Unlike `ONCE_KEY` it doesn't change when the level asks.
NO_GRANT_KEY = "no_grant"


def grantable(tool_name: str, metadata: Mapping[str, object] | None = None) -> bool:
    """Whether an approval of this call may leave a standing grant behind."""
    return once_only_reason(tool_name, metadata) is None


def once_only_reason(tool_name: str, metadata: Mapping[str, object] | None) -> str | None:
    """Why this call asks every time, so the card offers no standing approval; None when
    an approval of it may stand."""
    no_grant = metadata.get(NO_GRANT_KEY) if metadata else None
    if isinstance(no_grant, str) and no_grant:
        return no_grant
    if is_once(metadata):
        return once_reason(metadata) or "this call is approved on its own"
    return _ONCE_ONLY_REASONS.get(tool_name)


@dataclass(frozen=True)
class GrantInfo:
    """A live grant, for the operator's visible/revocable list."""

    tool_name: str
    expires_at: datetime


def covered_by_grant(
    tool_name: str | None, metadata: Mapping[str, object] | None, grants: Sequence[GrantInfo]
) -> bool:
    """Whether this conversation's active grants cover one deferred call: the rule shared
    by the engine's park-time split and the approve route's resume-time re-check."""
    if tool_name is None or not grantable(tool_name, metadata):
        return False
    return any(grant.tool_name == tool_name for grant in grants)


class ApprovalGrantStore:
    def __init__(self, db_engine: Engine, ttl_s: float) -> None:
        self._db: Engine = db_engine
        self._ttl: timedelta = timedelta(seconds=ttl_s)

    async def grant(self, owner_id: str, conversation_id: str, tool_name: str) -> datetime:
        """Record (or refresh) a conversation-scoped auto-approval for ``tool_name``.
        Returns the new expiry."""
        expires_at = utcnow() + self._ttl

        def work(session: Session) -> datetime:
            # Upsert over uq_approval_grant_scope: select-then-insert would race two
            # concurrent approvals of one tool into an IntegrityError.
            stmt = (
                upsert(self._db, ApprovalGrant)
                .values(
                    id=new_id(),
                    owner_id=owner_id,
                    conversation_id=conversation_id,
                    tool_name=tool_name,
                    command_prefix="",
                    created_at=utcnow(),
                    expires_at=expires_at,
                )
                .on_conflict_do_update(
                    index_elements=[
                        "owner_id",
                        "conversation_id",
                        "tool_name",
                        "command_prefix",
                    ],
                    set_={"expires_at": expires_at},
                )
            )
            _ = session.exec(stmt)
            return expires_at

        return await in_session(self._db, work)

    async def list(self, owner_id: str, conversation_id: str) -> list[GrantInfo]:
        """Live (non-expired) grants in this conversation — the operator's revocable view,
        and what both grant-coverage checks are answered against."""
        if not conversation_id:
            return []
        now = utcnow()

        def work(session: Session) -> list[GrantInfo]:
            rows = session.exec(
                select(ApprovalGrant)
                .where(ApprovalGrant.owner_id == owner_id)
                .where(ApprovalGrant.conversation_id == conversation_id)
            ).all()
            live: list[GrantInfo] = []
            expired_ids: list[str] = []
            # Expiry is compared in Python because SQLite returns naive datetimes. Lapsed
            # rows, rows on once-only tools and command-scoped rows are pruned on read by an
            # idempotent bulk delete.
            for r in rows:
                if (
                    as_utc(r.expires_at) > now
                    and r.tool_name not in ONCE_ONLY_TOOLS
                    and not r.command_prefix
                ):
                    live.append(GrantInfo(tool_name=r.tool_name, expires_at=as_utc(r.expires_at)))
                else:
                    expired_ids.append(r.id)
            if expired_ids:
                _ = session.exec(
                    delete(ApprovalGrant).where(col(ApprovalGrant.id).in_(expired_ids))
                )
            return live

        return await in_session(self._db, work)

    async def revoke(self, owner_id: str, conversation_id: str, tool_name: str) -> None:
        """Drop one grant — the next call it covered asks again."""

        def work(session: Session) -> None:
            _ = session.exec(
                delete(ApprovalGrant)
                .where(col(ApprovalGrant.owner_id) == owner_id)
                .where(col(ApprovalGrant.conversation_id) == conversation_id)
                .where(col(ApprovalGrant.tool_name) == tool_name)
            )

        await in_session(self._db, work)
