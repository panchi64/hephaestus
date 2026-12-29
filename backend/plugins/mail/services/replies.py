"""Replies suggested in the operator's own voice (`EMAIL-3`), and learning that voice."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import suppress

from .accounts import AccountStore
from .cache import MailCache
from .connections import Connections
from .drafts import KIND_SUGGESTED, DraftStore, DraftView, StyleProfileStore
from .errors import MailError
from .message_rows import MessageDetail
from .models import ROLE_SENT
from .quoting import split_body
from .style import SAMPLE_LIMIT, MailStyle


class SuggestedReplies:
    def __init__(
        self,
        accounts: AccountStore,
        connections: Connections,
        cache: MailCache,
        drafts: DraftStore,
        profiles: StyleProfileStore,
        style: MailStyle,
        *,
        read: Callable[[str, str], Awaitable[MessageDetail]],
    ) -> None:
        """``read`` opens a message by owner and id, with its body."""
        self._accounts: AccountStore = accounts
        self._connections: Connections = connections
        self._cache: MailCache = cache
        self._drafts: DraftStore = drafts
        self._profiles: StyleProfileStore = profiles
        self._style: MailStyle = style
        self._read: Callable[[str, str], Awaitable[MessageDetail]] = read

    async def learn_style(self, owner_id: str, account_id: str) -> str | None:
        """Learn the operator's writing style from their Sent folder. A hand-edited
        profile is left alone — their own description of their voice outranks ours."""
        stored = await self._profiles.get(owner_id)
        if stored is not None and stored.edited:
            return stored.profile
        transport = await self._connections.open(await self._accounts.row(owner_id, account_id))
        sent = next((f for f in await transport.list_folders() if f.role == ROLE_SENT), None)
        if sent is None:
            raise MailError("this account has no Sent folder to learn from")
        headers = await transport.list_messages(sent.id, limit=SAMPLE_LIMIT)
        samples: list[str] = []
        for header in headers:
            with suppress(MailError):
                body = await transport.fetch(sent.id, header.uid)
                # Learn from what the operator wrote, not the history they quoted under it.
                samples.append(split_body(body.text).reply)
        profile = await self._style.learn(owner_id, samples)
        if profile is None:
            return stored.profile if stored is not None else None
        _ = await self._profiles.set(owner_id, profile, sample_count=len(samples), edited=False)
        return profile

    async def suggest(self, owner_id: str, message_id: str, *, count: int = 1) -> list[DraftView]:
        """Pre-generate reply drafts for a message, using the prior exchange with that
        sender and the learned style. Returns already-stored suggestions when they exist,
        so opening a message twice doesn't re-spend model calls."""
        existing = await self._drafts.suggestions_for(owner_id, message_id)
        if existing:
            return existing
        detail = await self._read(owner_id, message_id)
        stored = await self._profiles.get(owner_id)
        context = await self._cache.list_messages(
            owner_id, account_id=detail.message.account_id, limit=50
        )
        prior = [
            await self._cache.get(owner_id, view.id)
            for view in context
            if view.from_address == detail.message.from_address
            and not view.same_email(detail.message)
        ][:3]
        made: list[DraftView] = []
        for _ in range(max(1, count)):
            draft = await self._style.draft_reply(
                owner_id,
                detail,
                profile=stored.profile if stored is not None else None,
                context=prior,
            )
            if draft is None:
                break
            made.append(
                await self._drafts.create(
                    owner_id,
                    detail.message.account_id,
                    in_reply_to_id=message_id,
                    kind=KIND_SUGGESTED,
                    to=[detail.message.from_address],
                    subject=detail.message.subject,
                    body=draft.body,
                    label=draft.label,
                )
            )
        return made
