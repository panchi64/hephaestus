"""The operator's own email labels: listing, creating, renaming, deleting and applying them.

Every change is made at the mail service first and followed in the cache only once it is
accepted, so a refusal leaves both sides as they were.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass

from core.exceptions import NotFoundError
from core.keyed_locks import KeyedLocks

from .errors import MailConflictError, MailError, MailReconnectError, MailUnsupportedError
from .models import MailLabel
from .service import MailService
from .transport import LabelStore
from .unfinished_renames import UnfinishedRenames

#: Gmail's limit, the tightest of the services that state one.
_NAME_MAX = 225


@dataclass(frozen=True, slots=True)
class LabelList:
    """An account's labels. ``supported`` is false where the service has none; ``blocked``
    says why they can't be managed, where it does."""

    labels: tuple[MailLabel, ...] = ()
    supported: bool = True
    blocked: str | None = None


class MailLabels:
    def __init__(self, mail: MailService, unfinished: UnfinishedRenames) -> None:
        self._mail: MailService = mail
        self._unfinished: UnfinishedRenames = unfinished
        # One change at a time per account: a name is checked against the list, then used.
        self._locks: KeyedLocks[str] = KeyedLocks()

    async def all(self, owner_id: str, account_id: str) -> LabelList:
        try:
            store = await self._store(owner_id, account_id)
            return LabelList(labels=tuple(await store.all()))
        except MailUnsupportedError:
            return LabelList(supported=False)
        except MailReconnectError as exc:
            return LabelList(blocked=str(exc))

    async def create(self, owner_id: str, account_id: str, name: str) -> MailLabel:
        name = _checked(name)
        async with self._locks.holding(account_id):
            store = await self._store(owner_id, account_id)
            await self._require_free(owner_id, account_id, name, await store.all())
            made = await store.create(name)
            # The name is this label's now, so a rename to it would no longer be resuming.
            await self._unfinished.drop(account_id, name=name)
            return made

    async def rename(
        self, owner_id: str, account_id: str, label_id: str, name: str
    ) -> Mapping[str, MailLabel]:
        """Rename a label. Returns what changed by its old id, the label itself always
        included."""
        name = _checked(name)
        async with self._locks.holding(account_id):
            store = await self._store(owner_id, account_id)
            labels = await store.all()
            label = _find(label_id, labels)
            if name == label.name:
                return {label.id: label}
            if name.startswith(f"{label.name}/"):
                raise MailError("a label can't be nested under itself")
            if not await self._unfinished.has(account_id, label.id, name):
                others = [other for other in labels if other.id != label.id]
                await self._require_free(owner_id, account_id, name, others)
                await self._unfinished.add(account_id, label.id, name)
            try:
                renamed = await store.rename(label, name)
            except MailConflictError:
                await self._unfinished.drop(account_id, label_id=label.id, name=name)
                raise
            await self._unfinished.drop(account_id, label_id=label.id)
            await self._mail.cache.relabel(account_id, dict(renamed))
            self._mail.sync.expire(account_id)
            return renamed

    async def delete(self, owner_id: str, account_id: str, label_id: str) -> None:
        async with self._locks.holding(account_id):
            store = await self._store(owner_id, account_id)
            label = _find(label_id, await store.all())
            await store.delete(label)
            await self._unfinished.drop(account_id, label_id=label.id)
            await self._mail.cache.relabel(account_id, {label.id: None})

    async def change(
        self, owner_id: str, message_id: str, *, add: Sequence[str], remove: Sequence[str]
    ) -> None:
        """Put labels on a message and take others off, by id."""
        if set(add) & set(remove):
            raise MailError("a label can't be both added and removed")
        message = (await self._mail.cache.get(owner_id, message_id)).message
        async with self._locks.holding(message.account_id):
            store = await self._store(owner_id, message.account_id)
            # An Outlook email can carry a category that is no longer on the account's list.
            known = [*await store.all(), *message.labels]
            added = [_find(label_id, known) for label_id in add]
            removed = [_find(label_id, known) for label_id in remove]
            if not added and not removed:
                return
            await store.apply(message.folder, message.uid, add=added, remove=removed)
            await self._mail.cache.change_labels(message_id, add=added, remove=removed)
            # The label's own listing gains or loses the message.
            self._mail.sync.expire(message.account_id)

    async def _store(self, owner_id: str, account_id: str) -> LabelStore:
        transport = await self._mail.transport(owner_id, account_id)
        store = transport.labels()
        if store is None:
            raise MailUnsupportedError("this account's mail service has no labels")
        return store

    async def _require_free(
        self, owner_id: str, account_id: str, name: str, labels: Iterable[MailLabel]
    ) -> None:
        folders = await self._mail.list_folders(owner_id, account_id)
        taken = {label.name.casefold() for label in labels}
        taken |= {name.casefold() for folder in folders for name in (folder.name, folder.id)}
        if name.casefold() in taken:
            raise MailConflictError(f"there is already a label or folder named {name!r}")


def _checked(name: str) -> str:
    name = name.strip()
    if not name:
        raise MailError("a label needs a name")
    if len(name) > _NAME_MAX:
        raise MailError(f"a label's name can have at most {_NAME_MAX} characters")
    if not name.isprintable():
        raise MailError("a label's name can't have line breaks or control characters")
    # Over IMAP, a leading backslash marks one of Gmail's own.
    if name.startswith("\\") or not all(part.strip() for part in name.split("/")):
        raise MailError("a label's name can't start with a backslash or have an empty part")
    return name


def _find(label_id: str, labels: Iterable[MailLabel]) -> MailLabel:
    """The label with that id. A change is made only to one that is listed, which leaves the
    service's own folders out of reach."""
    label = next((label for label in labels if label.id == label_id), None)
    if label is None:
        raise NotFoundError(f"no such label: {label_id}")
    return label
