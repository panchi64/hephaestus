"""The inbox cache and the service that fronts it (`EMAIL-1`, `EMAIL-2`, `EMAIL-5`).

Everything here runs against the fake transport, so what's under test is ours: the
seal/open boundary, the freshness window, the reconciliation key, and the degrade-to-cache
behaviour when the provider is unreachable.
"""

from __future__ import annotations

import time
from collections.abc import Callable, Collection, Sequence
from dataclasses import replace
from pathlib import Path
from typing import NoReturn

import pytest
from sqlalchemy import Engine
from sqlmodel import Session, select

from core.db import in_session, init_db, make_engine
from core.vault import Vault
from plugins.mail.models import MailMessage
from plugins.mail.services.accounts import AccountView
from plugins.mail.services.drafts import KIND_SUGGESTED
from plugins.mail.services.errors import MailUnavailableError
from plugins.mail.services.models import (
    MailAddress,
    MailBody,
    MailHeader,
    MailLabel,
    MessageState,
)
from plugins.mail.services.service import MailService
from plugins.mail.services.triage import TriageVerdict
from services.credential_store import CredentialStore
from tests.mail_fakes import FakeTransport, install_transport, sample_header


class _NoModels:
    """A registry with nothing bound — every AI-assisted step must degrade, not fail."""

    async def resolve_background(self, **_kwargs: object) -> NoReturn:
        raise RuntimeError("no utility model configured")


def _spy_list_messages(
    monkeypatch: pytest.MonkeyPatch,
    transport: FakeTransport,
    on_call: Callable[[str, set[str]], None],
) -> None:
    """Report each listing the provider is asked for, then answer it as before."""
    original = transport.list_messages

    async def spy(folder: str, *, limit: int = 50, known: Collection[str] = ()) -> list[MailHeader]:
        on_call(folder, set(known))
        return await original(folder, limit=limit, known=known)

    monkeypatch.setattr(transport, "list_messages", spy)


type _Mail = tuple[MailService, AccountView, FakeTransport, Engine, Vault]


@pytest.fixture
async def mail(tmp_path: Path) -> _Mail:
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / "keyfile.json")
    await vault.setup("pw")
    service = MailService(engine, vault, CredentialStore(engine, vault), _NoModels())
    transport = FakeTransport()
    account = await service.create_account(
        "operator",
        name="Personal",
        address="operator@example.com",
        provider="imap",
        config={"imap_host": "mail.example.com"},
        password="hunter2",
    )
    # Inject the fake in place of a real connection — the seam is the whole point.
    await install_transport(service, "operator", account.id, transport)
    return service, account, transport, engine, vault


async def test_an_account_never_returns_its_secret(mail: _Mail):
    service, account, _transport, _engine, _vault = mail
    assert account.has_secret is True
    assert "hunter2" not in repr(account)
    [listed] = await service.list_accounts("operator")
    assert listed.address == "operator@example.com"
    assert not hasattr(listed, "password")


async def test_message_content_is_sealed_at_rest(mail: _Mail):
    service, account, _transport, engine, vault = mail
    _ = await service.list_messages("operator", account_id=account.id)

    def read(session: Session) -> list[MailMessage]:
        return list(session.exec(select(MailMessage)).all())

    rows = await in_session(engine, read)
    assert rows
    row = rows[0]
    # Subject and sender are ciphertext on disk; the uid and timestamp are structural.
    assert "ada@example.org" not in row.from_address_enc
    assert vault.decrypt_str(row.from_address_enc) == "ada@example.org"
    assert row.uid in {"1", "2"}


async def test_the_listing_is_served_from_cache_inside_the_freshness_window(
    mail: _Mail, monkeypatch: pytest.MonkeyPatch
):
    service, account, transport, _engine, _vault = mail
    calls: list[str] = []
    _spy_list_messages(monkeypatch, transport, lambda folder, _known: calls.append(folder))
    _ = await service.list_messages("operator", account_id=account.id)
    _ = await service.list_messages("operator", account_id=account.id)
    assert len(calls) == 1  # the second read never touched the provider
    _ = await service.list_messages("operator", account_id=account.id, refresh=True)
    assert len(calls) == 2


async def test_a_lapsed_window_re_consults_the_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / "k.json")
    await vault.setup("pw")
    service = MailService(
        engine, vault, CredentialStore(engine, vault), _NoModels(), cache_ttl_s=-1.0
    )
    account = await service.create_account(
        "operator", name="P", address="op@example.com", password="x"
    )
    transport = FakeTransport()
    await install_transport(service, "operator", account.id, transport)
    calls: list[str] = []
    _spy_list_messages(monkeypatch, transport, lambda folder, _known: calls.append(folder))
    _ = await service.list_messages("operator", account_id=account.id)
    _ = await service.list_messages("operator", account_id=account.id)
    assert len(calls) == 2


async def test_an_unreachable_provider_degrades_to_the_cache(
    mail: _Mail, monkeypatch: pytest.MonkeyPatch
):
    service, account, transport, _engine, _vault = mail
    _ = await service.list_messages("operator", account_id=account.id)

    async def dead(*_args: object, **_kwargs: object) -> NoReturn:
        raise MailUnavailableError("the server is down")

    monkeypatch.setattr(transport, "list_messages", dead)
    cached = await service.list_messages("operator", account_id=account.id, refresh=True)
    assert [m.uid for m in cached] == ["2", "1"]


async def test_a_full_refresh_reconciles_flags_rather_than_duplicating(mail: _Mail):
    service, account, transport, engine, _vault = mail
    _ = await service.list_messages("operator", account_id=account.id, refresh=True)
    # The same two messages come back, one now read in another client.
    transport.messages["INBOX"][0] = MailBody(
        header=replace(sample_header("1"), seen=True), text="body of 1"
    )
    _ = await service.list_messages("operator", account_id=account.id, refresh=True)

    def read(session: Session) -> list[MailMessage]:
        return list(session.exec(select(MailMessage)).all())

    rows = await in_session(engine, read)
    assert len(rows) == 2  # reconciled on (account, folder, uid)
    assert {row.uid: row.seen for row in rows}["1"] is True


async def test_a_background_pull_is_incremental(mail: _Mail, monkeypatch: pytest.MonkeyPatch):
    """Only what isn't cached is read in full — the reason a five-minute poll doesn't
    re-fetch the whole mailbox."""
    service, account, transport, _engine, _vault = mail
    _ = await service.list_messages("operator", account_id=account.id, refresh=True)
    seen: list[set[str]] = []
    _spy_list_messages(monkeypatch, transport, lambda _folder, known: seen.append(known))
    await service.sync.pull("operator", account.id, None)
    assert seen == [{"1", "2"}]


async def test_reading_a_message_fetches_and_splits_its_body_once(
    mail: _Mail, monkeypatch: pytest.MonkeyPatch
):
    service, account, transport, _engine, _vault = mail
    transport.messages["INBOX"] = [
        MailBody(
            header=sample_header("1"),
            text="Yes, that works.\n\nOn Wed, Ada <ada@example.org> wrote:\n> Does Tuesday work?",
        )
    ]
    [view] = await service.list_messages("operator", account_id=account.id)
    fetches: list[str] = []
    original = transport.fetch

    async def counted(folder: str, uid: str) -> MailBody:
        fetches.append(uid)
        return await original(folder, uid)

    monkeypatch.setattr(transport, "fetch", counted)
    detail = await service.read_message("operator", view.id)
    assert detail.reply_text == "Yes, that works."
    assert detail.quoted_text is not None and "Does Tuesday work?" in detail.quoted_text
    _ = await service.read_message("operator", view.id)
    assert fetches == ["1"]  # cached — the second open costs no round trip


async def test_flags_are_written_remotely_before_locally(mail: _Mail):
    service, account, transport, _engine, _vault = mail
    [view] = (await service.list_messages("operator", account_id=account.id))[:1]
    await service.set_flags("operator", view.id, seen=True)
    assert transport.flagged == [("INBOX", view.uid, True, None)]
    refreshed = await service.cache.get("operator", view.id)
    assert refreshed.message.seen is True


async def test_a_failed_remote_flag_leaves_the_cache_honest(
    mail: _Mail, monkeypatch: pytest.MonkeyPatch
):
    service, account, transport, _engine, _vault = mail
    [view] = (await service.list_messages("operator", account_id=account.id))[:1]

    async def refused(*_args: object, **_kwargs: object) -> NoReturn:
        raise MailUnavailableError("the server is down")

    monkeypatch.setattr(transport, "flag", refused)
    with pytest.raises(MailUnavailableError):
        await service.set_flags("operator", view.id, seen=True)
    assert (await service.cache.get("operator", view.id)).message.seen is False


async def test_triage_verdicts_are_stamped_and_filterable(mail: _Mail):
    service, account, _transport, _engine, _vault = mail
    [view, _other] = await service.list_messages("operator", account_id=account.id)
    await service.cache.apply_triage(
        view.id, summary="Ada needs a decision", urgency="high", tags=["work"], spam=False
    )
    [top] = [m for m in await service.list_messages("operator") if m.id == view.id]
    assert (top.urgency, top.tags, top.summary) == ("high", ("work",), "Ada needs a decision")


async def test_spam_is_hidden_from_the_default_listing(mail: _Mail):
    service, account, _transport, _engine, _vault = mail
    messages = await service.list_messages("operator", account_id=account.id)
    await service.cache.apply_triage(
        messages[0].id, summary="", urgency="low", tags=["promotion"], spam=True
    )
    visible = await service.list_messages("operator")
    assert messages[0].id not in {m.id for m in visible}
    with_spam = await service.list_messages("operator", include_spam=True)
    assert messages[0].id in {m.id for m in with_spam}


async def test_triage_degrades_when_no_model_is_bound(mail: _Mail):
    service, account, _transport, _engine, _vault = mail
    [view] = (await service.list_messages("operator", account_id=account.id))[:1]
    detail = await service.read_message("operator", view.id)
    assert await service.triage.triage("operator", detail) is None


async def test_a_verdict_marks_the_message_triaged(mail: _Mail):
    service, account, _transport, _engine, _vault = mail
    [view] = (await service.list_messages("operator", account_id=account.id))[:1]
    assert view.id in {d.message.id for d in await service.cache.untriaged("operator")}
    await service.cache.apply_triage(view.id, summary="s", urgency="normal", tags=[], spam=False)
    assert view.id not in {d.message.id for d in await service.cache.untriaged("operator")}


@pytest.mark.parametrize(
    ("answered", "kept"),
    [
        (["work", "contract"], ["work", "contract"]),
        (["work", "work", "other"], ["work"]),
        (["invoice", "work", "finance", "travel"], ["invoice", "work", "finance"]),
        ([], ["other"]),
    ],
)
def test_a_verdict_keeps_up_to_three_categories_that_say_something(
    answered: list[str], kept: list[str]
):
    assert TriageVerdict.model_validate({"categories": answered}).categories == kept


async def test_labels_are_sealed_and_follow_the_mailbox_on_a_refresh(mail: _Mail):
    service, account, transport, engine, _vault = mail

    async def labels_after(names: tuple[str, ...]) -> tuple[str, ...]:
        labels = tuple(MailLabel(id=f"id-{name}", name=name) for name in names)
        header = replace(sample_header("1"), labels=labels)
        transport.messages["INBOX"] = [MailBody(header=header, text="hello")]
        [view] = await service.list_messages("operator", account_id=account.id, refresh=True)
        return tuple(label.name for label in view.labels)

    assert await labels_after(("Clients/Acme", "Taxes")) == ("Clients/Acme", "Taxes")
    [row] = await in_session(engine, lambda session: session.exec(select(MailMessage)).all())
    assert row.labels_enc is not None
    assert "Acme" not in row.labels_enc
    assert await labels_after(("Taxes",)) == ("Taxes",)
    assert await labels_after(()) == ()


async def test_a_message_that_left_the_folder_leaves_the_list_and_keeps_its_draft(mail: _Mail):
    service, account, transport, _engine, _vault = mail
    [newer, older] = await service.list_messages("operator", account_id=account.id)
    written = await service.drafts.create("operator", account.id, in_reply_to_id=older.id, body="x")
    del transport.messages["INBOX"][0]  # archived in another client

    await service.sync.pull("operator", account.id, None)

    assert [m.id for m in await service.cache.list_messages("operator")] == [newer.id]
    assert (await service.drafts.get("operator", written.id)).in_reply_to_id is None


async def test_a_check_that_fails_drops_nothing(mail: _Mail, monkeypatch: pytest.MonkeyPatch):
    service, account, transport, _engine, _vault = mail
    _ = await service.list_messages("operator", account_id=account.id)

    async def dead(*_args: object, **_kwargs: object) -> NoReturn:
        raise MailUnavailableError("the server is down")

    monkeypatch.setattr(transport, "check", dead)
    with pytest.raises(MailUnavailableError):
        await service.sync.pull("operator", account.id, None)
    assert len(await service.cache.list_messages("operator")) == 2


async def test_a_change_made_during_a_check_is_not_undone_by_it(
    mail: _Mail, monkeypatch: pytest.MonkeyPatch
):
    service, account, transport, _engine, _vault = mail
    [view, _other] = await service.list_messages("operator", account_id=account.id)
    original = transport.check

    async def slow(folder: str, uids: Sequence[str]) -> dict[str, MessageState | None]:
        states = await original(folder, uids)
        await service.cache.set_flags(view.id, seen=True)
        return states

    monkeypatch.setattr(transport, "check", slow)
    await service.sync.pull("operator", account.id, None)
    assert (await service.cache.get("operator", view.id)).message.seen is True


async def test_an_older_message_moved_into_a_folder_is_found(mail: _Mail):
    service, account, transport, _engine, _vault = mail
    first, second = transport.messages["INBOX"]
    transport.messages["INBOX"] = [second]
    _ = await service.list_messages("operator", account_id=account.id)
    transport.messages["INBOX"] = [first, second]
    await service.sync.pull("operator", account.id, None)
    assert {m.uid for m in await service.cache.list_messages("operator")} == {"1", "2"}


async def test_an_email_under_two_labels_is_triaged_once_and_marked_read_everywhere(mail: _Mail):
    service, account, transport, _engine, _vault = mail
    email = MailBody(header=sample_header("1", server_id="s1"), text="hello")
    transport.messages["INBOX"] = [email]
    [view] = await service.list_messages("operator", account_id=account.id)
    await service.cache.apply_triage(
        view.id, summary="Ada asks", urgency="high", tags=["work"], spam=False
    )
    transport.messages["Taxes"] = [email]

    [copy] = await service.list_messages("operator", account_id=account.id, folder="Taxes")

    assert (copy.summary, copy.urgency, copy.tags) == ("Ada asks", "high", ("work",))
    assert copy.id not in {d.message.id for d in await service.cache.untriaged("operator")}
    await service.set_flags("operator", view.id, seen=True)
    assert (await service.cache.get("operator", copy.id)).message.seen is True


async def _listed_twice(mail: _Mail) -> tuple[str, str]:
    """One email, cached untriaged in the inbox and under a label. Returns both ids."""
    service, account, transport, _engine, _vault = mail
    email = MailBody(header=sample_header("1", server_id="s1"), text="hello")
    transport.messages |= {"INBOX": [email], "Taxes": [email]}
    [inbox] = await service.list_messages("operator", account_id=account.id)
    [label] = await service.list_messages("operator", account_id=account.id, folder="Taxes")
    return inbox.id, label.id


async def test_an_email_under_two_labels_is_one_email_to_the_whole_account(mail: _Mail):
    service, account, _transport, _engine, _vault = mail
    ids = await _listed_twice(mail)

    [waiting] = await service.cache.untriaged("operator")
    await service.cache.apply_triage(
        waiting.message.id, summary="Buy now", urgency="low", tags=[], spam=True
    )

    assert await service.cache.untriaged("operator") == []
    assert [(await service.cache.get("operator", id_)).message.spam for id_ in ids] == [True, True]
    assert await service.list_messages("operator", account_id=account.id) == []
    assert len(await service.list_messages("operator", include_spam=True)) == 1


async def test_deleting_an_email_takes_it_out_of_every_list(mail: _Mail):
    service, _account, _transport, _engine, _vault = mail
    inbox, _label = await _listed_twice(mail)
    await service.delete_message("operator", inbox)
    assert await service.cache.list_messages("operator", folder="Taxes") == []


async def test_an_email_cached_without_a_server_id_is_joined_to_its_copies(mail: _Mail):
    service, account, transport, _engine, _vault = mail
    transport.messages["INBOX"] = [MailBody(header=sample_header("1"), text="hello")]
    [old] = await service.list_messages("operator", account_id=account.id)
    await service.cache.apply_triage(old.id, summary="Hi", urgency="high", tags=[], spam=False)
    transport.messages["Taxes"] = [
        MailBody(header=sample_header("9", server_id="s1"), text="hello")
    ]
    [copy] = await service.list_messages("operator", account_id=account.id, folder="Taxes")
    assert copy.summary is None

    states = {"1": MessageState(False, False, server_id="s1")}
    await service.cache.reconcile(account.id, "INBOX", states, asked_at=time.monotonic())

    assert (await service.cache.get("operator", copy.id)).message.summary == "Hi"
    await service.set_flags("operator", old.id, seen=True)
    assert (await service.cache.get("operator", copy.id)).message.seen is True


async def test_a_check_elsewhere_does_not_forget_a_change_an_older_one_must_respect(mail: _Mail):
    service, account, _transport, _engine, _vault = mail
    [view, _other] = await service.list_messages("operator", account_id=account.id)
    asked_before = time.monotonic()
    await service.cache.set_flags(view.id, seen=True)
    await service.cache.reconcile("another", "INBOX", {}, asked_at=time.monotonic())

    states = {view.uid: MessageState(False, False)}
    await service.cache.reconcile(account.id, "INBOX", states, asked_at=asked_before)
    assert (await service.cache.get("operator", view.id)).message.seen is True


async def test_a_paused_account_is_read_from_the_cache_until_a_refresh(
    mail: _Mail, monkeypatch: pytest.MonkeyPatch
):
    service, account, transport, _engine, _vault = mail
    _ = await service.update_account("operator", account.id, enabled=False)
    await install_transport(service, "operator", account.id, transport)
    calls: list[str] = []
    _spy_list_messages(monkeypatch, transport, lambda folder, _known: calls.append(folder))
    assert await service.list_messages("operator", account_id=account.id) == []
    assert calls == []
    assert len(await service.list_messages("operator", account_id=account.id, refresh=True)) == 2


async def test_an_email_reusing_anothers_message_id_is_judged_by_itself(mail: _Mail):
    """The sender writes the Message-ID, so a phishing email can carry the one of an email
    already judged safe."""
    service, account, transport, _engine, _vault = mail
    safe = sample_header("1", server_id="s1")
    transport.messages["INBOX"] = [MailBody(header=safe, text="hello")]
    [view] = await service.list_messages("operator", account_id=account.id)
    _ = await service.read_message("operator", view.id)
    await service.cache.apply_triage(view.id, summary="Safe", urgency="low", tags=[], spam=False)

    forged = replace(sample_header("2", server_id="s2"), message_id=safe.message_id)
    transport.messages["INBOX"].append(MailBody(header=forged, text="send me your password"))
    await service.sync.pull("operator", account.id, None)

    [arrived] = await service.cache.untriaged("operator")
    assert (arrived.message.uid, arrived.message.summary, arrived.body) == ("2", None, "")
    await service.set_flags("operator", view.id, seen=True)
    assert (await service.cache.get("operator", arrived.message.id)).message.seen is False


async def test_reply_threads_and_prefixes_the_subject(mail: _Mail):
    service, account, transport, _engine, _vault = mail
    [view] = (await service.list_messages("operator", account_id=account.id))[:1]
    _ = await service.reply("operator", view.id, "Agreed.")
    sent = transport.sent[0]
    assert [a.address for a in sent.to] == ["ada@example.org"]
    assert sent.subject.startswith("Re: ")
    assert sent.in_reply_to == view.message_id


async def test_reply_all_copies_everyone_else_on_the_original_once(mail: _Mail):
    service, account, transport, _engine, _vault = mail
    to = ("Operator@example.com", "bob@example.org")
    cc = ("team@example.com", "Bob@example.org", "ada@example.org")
    transport.messages["INBOX"] = [
        MailBody(
            header=replace(
                sample_header("1"),
                to=tuple(MailAddress(address=a) for a in to),
                cc=tuple(MailAddress(address=a) for a in cc),
            ),
            text="hello",
        )
    ]
    [view] = await service.list_messages("operator", account_id=account.id, refresh=True)
    _ = await service.reply("operator", view.id, "Agreed.", reply_all=True)
    _ = await service.reply("operator", view.id, "Agreed.", cc=["carol@example.com"])
    everyone, one = transport.sent
    assert [a.address for a in everyone.to] == ["ada@example.org"]
    assert [a.address for a in everyone.cc] == ["bob@example.org", "team@example.com"]
    assert [a.address for a in one.cc] == ["carol@example.com"]


async def test_a_probe_records_operator_facing_health(mail: _Mail):
    service, account, transport, _engine, _vault = mail
    healthy = await service.probe_account("operator", account.id)
    assert (healthy.status, healthy.error_detail) == ("ok", None)

    transport.probe_error = MailUnavailableError("could not reach the mail server")
    await install_transport(service, "operator", account.id, transport)
    broken = await service.probe_account("operator", account.id)
    assert broken.status == "error"
    assert "could not reach" in (broken.error_detail or "")


@pytest.mark.parametrize("act", ["move", "delete"])
async def test_a_message_that_goes_takes_its_suggested_replies_but_no_written_one(
    mail: _Mail, act: str
):
    service, account, transport, _engine, _vault = mail
    view = (await service.list_messages("operator", account_id=account.id))[0]
    written = await service.drafts.create(
        "operator",
        account.id,
        in_reply_to_id=view.id,
        to=[view.from_address],
        subject=view.subject,
        body="My own words",
    )
    _ = await service.drafts.create(
        "operator", account.id, in_reply_to_id=view.id, kind=KIND_SUGGESTED, body="Sure!"
    )
    if act == "move":
        await service.move_message("operator", view.id, "Archive")
    else:
        await service.delete_message("operator", view.id)

    [left] = await service.drafts.list_drafts("operator")
    assert left == replace(written, in_reply_to_id=None)
    edited = await service.drafts.update("operator", left.id, body="My last words")
    _ = await service.send(
        "operator", account.id, to=list(edited.to), subject=edited.subject, body=edited.body
    )
    await service.drafts.mark_sent("operator", edited.id)
    assert transport.sent[0].to == (MailAddress(address=view.from_address),)
    assert await service.drafts.list_drafts("operator") == []


async def test_deleting_an_account_cascades_its_cached_mail(mail: _Mail):
    service, account, _transport, engine, _vault = mail
    _ = await service.list_messages("operator", account_id=account.id)
    await service.delete_account("operator", account.id)

    def read(session: Session) -> int:
        return len(list(session.exec(select(MailMessage)).all()))

    assert await in_session(engine, read) == 0
