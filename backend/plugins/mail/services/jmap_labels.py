"""JMAP mailboxes that have no role, presented as labels.

A JMAP message can sit in several mailboxes at once, which is what makes them labels. It must
sit in at least one, so a message losing its last one goes to the archive.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import override

from services.shapes import as_dict, as_str, dict_list

from .errors import MailError
from .models import MailLabel, by_name
from .transport import LabelStore

#: One JMAP method call: its name, its arguments and the id its response comes back under.
type Call = tuple[str, dict[str, object], str]

_PAGE = 200


def all_mailboxes() -> Call:
    return "Mailbox/get", {"accountId": None, "ids": None}, "m0"


def _paths(mailboxes: Sequence[Mapping[str, object]]) -> dict[str, str]:
    """Every mailbox's name with its parents', as in ``Clients/Acme``, by id."""
    found = {str(mailbox["id"]): mailbox for mailbox in mailboxes}

    def path(mailbox_id: str, below: frozenset[str]) -> str:
        mailbox = found[mailbox_id]
        name = str(mailbox.get("name") or mailbox_id)
        parent = as_str(mailbox.get("parentId"))
        if parent is None or parent not in found or parent in below:
            return name
        return f"{path(parent, below | {mailbox_id})}/{name}"

    return {mailbox_id: path(mailbox_id, frozenset()) for mailbox_id in found}


def labels_among(mailboxes: Sequence[Mapping[str, object]]) -> dict[str, MailLabel]:
    """The mailboxes that are labels, by id."""
    paths = _paths(mailboxes)
    return {
        mailbox_id: MailLabel(id=mailbox_id, name=paths[mailbox_id])
        for mailbox in mailboxes
        if not mailbox.get("role") and (mailbox_id := str(mailbox["id"]))
    }


def labels_on(
    email: Mapping[str, object], labels: Mapping[str, MailLabel]
) -> tuple[MailLabel, ...]:
    return by_name(labels[mailbox] for mailbox in _mailboxes_of(email) if mailbox in labels)


def _mailboxes_of(email: Mapping[str, object]) -> set[str]:
    mailboxes = as_dict(email.get("mailboxIds")) or {}
    return {mailbox for mailbox, member in mailboxes.items() if member}


def require_done(response: Mapping[str, object], refused: str) -> None:
    """Raise when a ``/set`` names anything under ``refused``: the call itself succeeds."""
    for error in (as_dict(response.get(refused)) or {}).values():
        detail = as_dict(error) or {}
        reason = as_str(detail.get("description")) or as_str(detail.get("type"))
        raise MailError(f"the mail server refused the change: {reason or 'it gave no reason'}")


class JmapLabels(LabelStore):
    def __init__(self, call: Callable[[list[Call]], Awaitable[list[dict[str, object]]]]) -> None:
        self._call: Callable[[list[Call]], Awaitable[list[dict[str, object]]]] = call

    @override
    async def all(self) -> list[MailLabel]:
        return list(by_name(labels_among(await self._mailboxes()).values()))

    @override
    async def create(self, name: str) -> MailLabel:
        placed = _place(name, await self._mailboxes(), moving=None)
        [response] = await self._call(
            [("Mailbox/set", {"accountId": None, "create": {"new": placed}}, "s0")]
        )
        require_done(response, "notCreated")
        made = as_dict((as_dict(response.get("created")) or {}).get("new")) or {}
        if not made.get("id"):
            raise MailError("the mail server returned an unexpected response")
        return MailLabel(id=str(made["id"]), name=name)

    @override
    async def rename(self, label: MailLabel, name: str) -> dict[str, MailLabel]:
        mailboxes = await self._mailboxes()
        placed = _place(name, mailboxes, moving=label.id)
        [response] = await self._call(
            [("Mailbox/set", {"accountId": None, "update": {label.id: placed}}, "s0")]
        )
        require_done(response, "notUpdated")
        return {
            old.id: MailLabel(id=old.id, name=name + old.name[len(label.name) :])
            for old in labels_among(mailboxes).values()
            if old.id == label.id or old.name.startswith(f"{label.name}/")
        }

    @override
    async def delete(self, label: MailLabel) -> None:
        mailboxes = await self._mailboxes()
        if any(mailbox.get("parentId") == label.id for mailbox in mailboxes):
            raise MailError(f"{label.name!r} has labels nested under it; delete those first")
        await self._empty(label, _fallback(mailboxes))
        [response] = await self._call(
            [
                (
                    "Mailbox/set",
                    # A message that arrived meanwhile makes the server refuse. With this on,
                    # it would delete that message.
                    {"accountId": None, "destroy": [label.id], "onDestroyRemoveEmails": False},
                    "s0",
                )
            ]
        )
        require_done(response, "notDestroyed")

    @override
    async def apply(
        self, folder: str, uid: str, *, add: Sequence[MailLabel], remove: Sequence[MailLabel]
    ) -> None:
        get: dict[str, object] = {
            "accountId": None,
            "ids": [uid],
            "properties": ["id", "mailboxIds"],
        }
        found, listed = await self._call([("Email/get", get, "g0"), all_mailboxes()])
        emails = dict_list(found.get("list"))
        if not emails:
            raise MailError("that message is no longer on the server")
        mailboxes = _mailboxes_of(emails[0])
        dropped = {label.id for label in remove} & mailboxes
        patch: dict[str, object] = {f"mailboxIds/{label.id}": True for label in add}
        patch |= {f"mailboxIds/{mailbox}": None for mailbox in dropped}
        if not add and mailboxes == dropped:
            patch[f"mailboxIds/{_fallback(dict_list(listed.get('list')))}"] = True
        await self._update({uid: patch})

    async def _mailboxes(self) -> list[dict[str, object]]:
        [response] = await self._call([all_mailboxes()])
        return dict_list(response.get("list"))

    async def _update(self, patches: dict[str, dict[str, object]]) -> None:
        [response] = await self._call([("Email/set", {"accountId": None, "update": patches}, "e0")])
        require_done(response, "notUpdated")

    async def _empty(self, label: MailLabel, fallback: str) -> None:
        query: dict[str, object] = {
            "accountId": None,
            "filter": {"inMailbox": label.id},
            "limit": _PAGE,
        }
        get: dict[str, object] = {
            "accountId": None,
            "#ids": {"resultOf": "q0", "name": "Email/query", "path": "/ids"},
            "properties": ["id", "mailboxIds"],
        }
        done: set[str] = set()
        while True:
            _, found = await self._call(
                [("Email/query", dict(query), "q0"), ("Email/get", dict(get), "g0")]
            )
            patches: dict[str, dict[str, object]] = {}
            for email in dict_list(found.get("list")):
                alone = _mailboxes_of(email) <= {label.id}
                patches[str(email["id"])] = {
                    f"mailboxIds/{label.id}": None,
                    **({f"mailboxIds/{fallback}": True} if alone else {}),
                }
            if not patches:
                return
            if done & patches.keys():
                raise MailError(
                    f"some emails still have the label {label.name!r}; try again in a few minutes"
                )
            await self._update(patches)
            done |= patches.keys()


def _place(
    name: str, mailboxes: Sequence[Mapping[str, object]], *, moving: str | None
) -> dict[str, object]:
    """Where a label of this full name goes: under the closest mailbox its name starts with."""
    ids = {path: mailbox_id for mailbox_id, path in _paths(mailboxes).items()}
    parts = name.split("/")
    for depth in range(len(parts) - 1, 0, -1):
        parent = ids.get("/".join(parts[:depth]))
        if parent is not None and parent != moving:
            return {"name": "/".join(parts[depth:]), "parentId": parent}
    return {"name": name, "parentId": None}


def _fallback(mailboxes: Sequence[Mapping[str, object]]) -> str:
    """Where a message goes when it would be left in no mailbox."""
    roles = {str(mailbox.get("role") or ""): str(mailbox["id"]) for mailbox in mailboxes}
    found = roles.get("archive") or roles.get("inbox")
    if found is None:
        raise MailError("this account has no archive or inbox to keep the emails in")
    return found
