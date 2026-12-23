"""`BACKUP-1`: one file, encrypted under a separate secret, readable on another host."""

from __future__ import annotations

import gzip
import json
import tempfile
from io import BytesIO
from pathlib import Path

import pytest
from pydantic import JsonValue
from sqlalchemy import Engine
from sqlmodel import Session

from core.db import init_db, make_engine
from core.vault import Vault
from models.memory import Memory
from services.backup import (
    BackupFormatError,
    BackupSecretError,
    BackupService,
    BackupTooLargeError,
    discover_entities,
    sections,
)
from services.backup import envelope as envelope_module
from services.backup import service as service_module
from services.backup.envelope import open_file
from services.backup.manifest import BackupEntity
from services.backup.reader import OwnedRows
from services.embeddings import encode_vector
from services.memory import MemoryStore
from services.memory_files import MemoryFolder
from services.settings_store import SettingsStore

from ._json import obj, parse_json
from .test_memory import DegradedEmbedder

OWNER = "operator"
LOGIN_PASSWORD = "login-password"
BACKUP_SECRET = "correct horse battery staple"


async def _host(tmp_path: Path, name: str = "host") -> tuple[Engine, Vault, BackupService]:
    """A whole standalone install: its own DB, its own login vault, its own key."""
    engine = make_engine("sqlite:///:memory:")
    init_db(engine)
    vault = Vault(tmp_path / f"{name}-keyfile.json")
    await vault.setup(f"{name}-{LOGIN_PASSWORD}")
    return engine, vault, BackupService(engine, vault, SettingsStore(engine))


def _memories(engine: Engine, vault: Vault) -> MemoryStore:
    """Memories with no vector — the backup's job is the rows, not the embeddings, and a
    vector re-derives from the content on whichever host imports it."""
    folder = MemoryFolder(Path(tempfile.mkdtemp()) / "memory")
    return MemoryStore(engine, vault, DegradedEmbedder(), folder)


async def _seed(engine: Engine, vault: Vault) -> MemoryStore:
    store = _memories(engine, vault)
    _ = await store.remember(OWNER, "The operator's landlord is named Ferdinand")
    _ = await store.remember(OWNER, "Deploys go out on Thursdays", pinned=True)
    return store


def _payload(saved: bytes) -> dict[str, JsonValue]:
    return obj(parse_json(gzip.decompress(open_file(BACKUP_SECRET, BytesIO(saved)).payload)))


async def _export(backup: BackupService, *, include: list[str] | None = None) -> bytes:
    file, _manifest = await backup.export(OWNER, BACKUP_SECRET, include=include)
    saved = b"".join(file.chunks())
    assert len(saved) == file.size
    return saved


async def test_the_exported_file_carries_no_readable_user_data(tmp_path: Path):
    engine, vault, backup = await _host(tmp_path)
    _ = await _seed(engine, vault)

    file, manifest = await backup.export(OWNER, BACKUP_SECRET)
    # The whole file, as it would be written to disk.
    on_disk = b"".join(file.chunks())
    header = obj(parse_json(on_disk))

    assert b"Ferdinand" not in on_disk
    assert b"Thursdays" not in on_disk
    # Nor is any of it accidentally readable as text anywhere in the payload.
    assert b"memories" not in on_disk

    # Only bookkeeping is in the clear: a format, a version, a salt, an algorithm, a size.
    assert header["format"] == "hephaestus-backup"
    bookkeeping = {"format", "version", "created_at", "kdf", "cipher", "unpacked"}
    assert set(header) == {*bookkeeping, "payload"}

    assert dict((i.name, i.count) for i in manifest.items)["memories"] == 2


async def test_the_backup_secret_alone_opens_it_not_the_login_password(tmp_path: Path):
    engine, vault, backup = await _host(tmp_path)
    _ = await _seed(engine, vault)
    envelope = await _export(backup)

    # The login password is neither needed nor sufficient — this is what makes a backup
    # restorable on a host that has never seen this operator's login.
    with pytest.raises(BackupSecretError):
        _ = open_file(f"host-{LOGIN_PASSWORD}", BytesIO(envelope))
    with pytest.raises(BackupSecretError):
        _ = open_file("not-the-secret", BytesIO(envelope))

    contents = json.dumps(_payload(envelope))
    assert "Ferdinand" in contents  # decrypted, plainly, with the backup secret alone


async def test_a_tampered_header_fails_to_open(tmp_path: Path):
    engine, vault, backup = await _host(tmp_path)
    _ = await _seed(engine, vault)
    envelope = await _export(backup)

    # The header is bound into the ciphertext, so editing it is not a silent success.
    tampered = {**obj(parse_json(envelope)), "created_at": "1999-01-01T00:00:00+00:00"}
    with pytest.raises(BackupSecretError):
        _ = open_file(BACKUP_SECRET, BytesIO(json.dumps(tampered).encode()))


@pytest.mark.parametrize("indent", [None, 2])
@pytest.mark.parametrize("payload_first", [False, True])
async def test_a_file_saved_by_any_json_writer_opens(
    tmp_path: Path, indent: int | None, payload_first: bool
):
    """A browser may have re-serialized the file before saving it."""
    engine, vault, backup = await _host(tmp_path)
    _ = await _seed(engine, vault)
    original = await _export(backup)
    fields = obj(parse_json(original))
    if payload_first:
        fields = {"payload": fields.pop("payload"), **fields}
    separators = (",", ":") if indent is None else None

    rewritten = json.dumps(fields, indent=indent, separators=separators).encode()

    assert _payload(rewritten) == _payload(original)


async def test_a_payload_longer_than_one_read_survives_the_chunking(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    engine, vault, backup = await _host(tmp_path)
    _ = await _seed(engine, vault)
    monkeypatch.setattr(envelope_module, "_WRITE_CHUNK", 3)
    saved = await _export(backup)
    expected = _payload(saved)
    for size in (1, 5, 7, 4096):
        monkeypatch.setattr(envelope_module, "_READ_CHUNK", size)
        assert _payload(saved) == expected


async def test_a_damaged_or_foreign_file_is_named_as_one(tmp_path: Path):
    _, _, backup = await _host(tmp_path)
    saved = await _export(backup)
    fields = obj(parse_json(saved))
    kdf = obj(fields["kdf"])
    greedy = {**kdf, "params": {"t": 1, "m": 2**40, "p": 1}}
    damaged: list[bytes] = [
        b"",
        b"\x00" * 100_000,
        b"[1, 2]",
        saved[: len(saved) // 2],
        saved[:-1],
        json.dumps({**fields, "payload": "not base64!"}).encode(),
        json.dumps({**fields, "version": 99}).encode(),
        json.dumps({**fields, "kdf": {**kdf, "salt": ""}}).encode(),
        json.dumps({"payload": "", "kdf": 1}).encode(),
        # A cost no host should pay to find out the passphrase is wrong.
        json.dumps({**fields, "kdf": greedy}).encode(),
    ]
    for content in damaged:
        with pytest.raises(BackupFormatError):
            _ = open_file(BACKUP_SECRET, BytesIO(content))


async def test_a_payload_made_to_exhaust_memory_is_given_up_on(tmp_path: Path):
    _, _, backup = await _host(tmp_path)
    packed = BytesIO()
    with gzip.GzipFile(fileobj=packed, mode="wb") as gz:
        for _ in range(300):
            _ = gz.write(b" " * 1024 * 1024)
    # One file doesn't say what it unpacks to, and the other says less than it does.
    for stated in (0, 1024):
        file = envelope_module.seal(BACKUP_SECRET, packed.getvalue(), unpacked=stated)
        assert file.size < 1024 * 1024
        with pytest.raises(BackupTooLargeError):
            _ = await backup.import_backup(OWNER, BACKUP_SECRET, BytesIO(b"".join(file.chunks())))


async def test_an_export_knows_whether_this_host_would_take_it_back(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    engine, vault, backup = await _host(tmp_path)
    _ = await _seed(engine, vault)
    file, _ = await backup.export(OWNER, BACKUP_SECRET)
    opened = open_file(BACKUP_SECRET, BytesIO(b"".join(file.chunks())))
    assert file.unpacked == opened.unpacked == len(gzip.decompress(opened.payload))
    assert file.opens_here
    assert file.memory_needed >= file.size * 7

    for limit, least in (("MAX_FILE_BYTES", file.size), ("MAX_DOCUMENT_BYTES", file.unpacked)):
        for allowed, opens in ((least, True), (least - 1, False)):
            with monkeypatch.context() as patched:
                patched.setattr(envelope_module, limit, allowed)
                assert file.opens_here is opens
                source = BytesIO(b"".join(file.chunks()))
                if opens:
                    _ = await backup.import_backup(OWNER, BACKUP_SECRET, source)
                else:
                    with pytest.raises(BackupTooLargeError):
                        _ = await backup.import_backup(OWNER, BACKUP_SECRET, source)


async def test_too_much_for_one_file_is_an_error_either_way(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    engine, vault, backup = await _host(tmp_path)
    _ = await _seed(engine, vault)
    saved = await _export(backup)
    monkeypatch.setattr(envelope_module, "MAX_FILE_BYTES", len(saved) - 1)
    with pytest.raises(BackupTooLargeError):
        _ = open_file(BACKUP_SECRET, BytesIO(saved))
    monkeypatch.setattr(service_module, "MAX_PAYLOAD_BYTES", 1)
    with pytest.raises(BackupTooLargeError):
        _ = await backup.export(OWNER, BACKUP_SECRET)


async def test_it_decrypts_and_restores_on_a_completely_different_host(tmp_path: Path):
    source_engine, source_vault, source = await _host(tmp_path, "source")
    _ = await _seed(source_engine, source_vault)
    envelope = await _export(source)

    # A second install: different DB, different login password, different DEK.
    target_engine, target_vault, target = await _host(tmp_path, "target")
    report = await target.import_backup(OWNER, BACKUP_SECRET, BytesIO(envelope))
    assert report.imported["memories"] == 2

    restored = await _memories(target_engine, target_vault).list_memories(OWNER)
    assert {m.content for m in restored} == {
        "The operator's landlord is named Ferdinand",
        "Deploys go out on Thursdays",
    }
    assert [m.pinned for m in sorted(restored, key=lambda m: m.content)] == [True, False]


async def test_a_memory_with_a_vector_travels_without_it(tmp_path: Path):
    source_engine, source_vault, source = await _host(tmp_path, "source")
    with Session(source_engine) as session:
        session.add(
            Memory(
                owner_id=OWNER,
                content_enc=source_vault.encrypt_str("Deploys go out on Thursdays"),
                embedding_enc=encode_vector(source_vault, [0.5] * 768),
                embedding_model="embed-m",
                embedding_dim=768,
            )
        )
        session.commit()

    envelope = await _export(source, include=["memories"])

    target_engine, target_vault, target = await _host(tmp_path, "target")
    report = await target.import_backup(OWNER, BACKUP_SECRET, BytesIO(envelope))
    assert report.imported["memories"] == 1
    [restored] = await _memories(target_engine, target_vault).list_memories(OWNER)
    assert restored.content == "Deploys go out on Thursdays"
    assert not restored.has_embedding


async def test_include_selects_groups(tmp_path: Path):
    engine, vault, backup = await _host(tmp_path)
    _ = await _seed(engine, vault)

    file, manifest = await backup.export(OWNER, BACKUP_SECRET, include=["skills"])
    assert [i.name for i in manifest.items] == ["skills"]

    payload = _payload(b"".join(file.chunks()))
    assert set(obj(payload["sections"])) == {"skills"}


async def test_the_streamed_document_has_the_same_shape_every_entity_is_present(tmp_path: Path):
    # The JSON is written by hand, one entity at a time, and the importer looks tables up by
    # name, so an entity with no rows must still appear.
    engine, vault, backup = await _host(tmp_path)
    _ = await _seed(engine, vault)

    payload = _payload(await _export(backup))

    assert set(payload) == {"created_at", "sections"}
    expected: dict[str, set[str]] = {}
    for entity in discover_entities():
        expected.setdefault(entity.spec.section, set()).add(entity.name)
    grouped = obj(payload["sections"])
    assert {name: set(obj(tables)) for name, tables in grouped.items()} == expected
    assert all(isinstance(rows, list) for t in grouped.values() for rows in obj(t).values())


async def test_the_gzip_header_carries_no_second_timestamp(tmp_path: Path):
    # The document already stamps its own `created_at`; the container should not stamp a
    # different one beside it, where nothing reads it and everything has to ignore it.
    engine, vault, backup = await _host(tmp_path)
    _ = await _seed(engine, vault)

    envelope = await _export(backup)

    raw = open_file(BACKUP_SECRET, BytesIO(envelope)).payload
    assert raw[:2] == b"\x1f\x8b"  # gzip magic
    assert raw[4:8] == b"\x00\x00\x00\x00"  # MTIME field, zeroed


async def test_counting_a_group_does_not_read_its_rows(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
):
    # The backup screen's readout is a count, not an export: it must not load (and decrypt)
    # every row the operator owns just to call `len` on the result.
    engine, vault, backup = await _host(tmp_path)
    _ = await _seed(engine, vault)
    loaded: list[str] = []

    def streamed(_self: OwnedRows, entity: BackupEntity, _columns: tuple[str, ...]):
        loaded.append(entity.name)
        return iter(())

    monkeypatch.setattr(OwnedRows, "stream", streamed)

    counts = {item.name: item.count for item in await backup.counts(OWNER)}

    assert counts["memories"] == 2
    assert loaded == []


async def test_the_manifest_is_discovered_not_hardcoded():
    # Every group the export offers traces back to a `__backup__` marker on some entity.
    marked = {entity.spec.section for entity in discover_entities()}
    assert set(sections()) == marked
    assert {"memories", "skills", "settings", "preferences"} <= marked

    # The secrets manager is deliberately excluded: it has its own lock, and folding it
    # into a file protected by one backup secret would undo that.
    assert not any(e.model.__name__.startswith("Secret") for e in discover_entities())


async def test_the_last_export_is_remembered_and_absent_before_the_first(tmp_path: Path):
    _, _, backup = await _host(tmp_path)
    assert await backup.last_manifest(OWNER) is None

    _, manifest = await backup.export(OWNER, BACKUP_SECRET)
    # Building the file is not delivering it.
    assert await backup.last_manifest(OWNER) is None
    await backup.record_export(OWNER, manifest)
    remembered = await backup.last_manifest(OWNER)
    assert remembered is not None
    assert remembered.created_at == manifest.created_at
    assert remembered.items == manifest.items
