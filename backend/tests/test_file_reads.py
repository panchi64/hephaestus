"""What the agent last saw of each file, and the notice of changes it didn't make."""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from pathlib import Path

from pydantic_ai import FunctionToolset, RunContext
from pydantic_ai.messages import ModelMessage, UserPromptPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, FunctionModel

from agent.engine import build_chat_orchestrator
from core.container import ServiceContainer
from runs import RunRegistry
from services.home.reads import FileReads, content_hash
from services.home.within import read_within
from services.vm.guest_writes import GuestWrites
from services.vm.spec import Bind
from tools import RunDeps

from .vm_support import watched


def _seen(tmp_path: Path, text: str) -> tuple[FileReads, Path]:
    reads = FileReads()
    target = tmp_path / "a.txt"
    _ = target.write_text(text)
    reads.saw("c", tmp_path, "a.txt", "/home/agent/session/a.txt", content_hash(text.encode()))
    return reads, target


def _touch_later(target: Path, text: str) -> None:
    """Rewrite with a newer time, so a same-size edit still reads as a change."""
    before = target.stat().st_mtime_ns
    _ = target.write_text(text)
    os.utime(target, ns=(before + 1_000_000, before + 1_000_000))


async def test_an_outside_edit_arrives_once_with_its_diff_and_may_then_be_edited(tmp_path: Path):
    reads, target = _seen(tmp_path, "one\n")
    _touch_later(target, "one\ntwo\n")

    notice = await reads.outside_changes_notice("c")

    assert notice is not None and "/home/agent/session/a.txt:" in notice and "+two" in notice
    seen = reads.last("c", target)
    assert seen is not None and not seen.stale and seen.hash == content_hash(b"one\ntwo\n")
    assert await reads.outside_changes_notice("c") is None


async def test_an_unchanged_file_and_another_conversations_reads_raise_nothing(tmp_path: Path):
    reads, target = _seen(tmp_path, "one\n")

    assert await reads.outside_changes_notice("c") is None
    _touch_later(target, "two\n")
    assert await reads.outside_changes_notice("other") is None


async def test_a_deleted_file_is_named_and_forgotten(tmp_path: Path):
    reads, target = _seen(tmp_path, "one\n")
    target.unlink()

    notice = await reads.outside_changes_notice("c")

    assert notice is not None and "a.txt was deleted." in notice
    assert reads.last("c", target) is None


async def test_a_change_too_large_to_show_must_be_read_again(tmp_path: Path):
    reads, target = _seen(tmp_path, "one\n")
    _touch_later(target, "".join(f"line {n}\n" for n in range(2_000)))

    notice = await reads.outside_changes_notice("c")

    assert notice is not None and "read it again before editing it" in notice
    seen = reads.last("c", target)
    assert seen is not None and seen.stale


async def test_the_next_request_of_a_turn_carries_the_notice(tmp_path: Path):
    reads = FileReads()
    target = tmp_path / "a.txt"
    _ = target.write_text("one\n")
    toolset = FunctionToolset[RunDeps]()

    @toolset.tool(metadata={"reach": "read"})
    def operator_edits(ctx: RunContext[RunDeps]) -> str:
        """Stands in for the operator editing a file the agent read, mid-turn."""
        reads.saw(
            ctx.deps.run.id, tmp_path, "a.txt", "/home/agent/session/a.txt", content_hash(b"one\n")
        )
        _touch_later(target, "one\nfrom the operator\n")
        return "ok"

    seen_texts: list[str] = []

    async def model(
        messages: list[ModelMessage], _info: AgentInfo
    ) -> AsyncIterator[str | dict[int, DeltaToolCall]]:
        if len(messages) == 1:
            yield {0: DeltaToolCall(name="poke_operator_edits", json_args="{}")}
            return
        seen_texts.extend(
            str(part.content) for part in messages[-1].parts if isinstance(part, UserPromptPart)
        )
        yield "done"

    caps = ServiceContainer()
    caps.add(reads)
    orch = build_chat_orchestrator(
        "go",
        model=FunctionModel(stream_function=model),
        categories={"poke": toolset},
        capabilities=caps,
    )
    run = RunRegistry().submit(kind="chat", owner_id="operator", orchestrator=orch)
    await run.wait()

    assert any('kind="files-changed"' in t and "+from the operator" in t for t in seen_texts)


async def test_a_file_swapped_for_a_link_out_is_named_without_its_target(tmp_path: Path):
    secret = tmp_path.parent / f"{tmp_path.name}-secret.txt"
    _ = secret.write_text("the operator's private key\n")
    place = tmp_path / "place"
    place.mkdir()
    reads = FileReads()
    _ = (place / "a.txt").write_text("one\n")
    reads.saw("c", place, "a.txt", "/home/agent/session/a.txt", content_hash(b"one\n"))
    (place / "a.txt").unlink()
    (place / "a.txt").symlink_to(secret)

    notice = await reads.outside_changes_notice("c")

    assert notice is not None and "read it again before editing it" in notice
    assert "private key" not in notice
    seen = reads.last("c", place / "a.txt")
    assert seen is not None and seen.stale


def test_no_read_goes_through_a_linked_folder_or_a_fifo(tmp_path: Path):
    outside = tmp_path / "outside"
    outside.mkdir()
    _ = (outside / "a.txt").write_text("secret\n")
    place = tmp_path / "place"
    place.mkdir()
    (place / "sub").symlink_to(outside)
    os.mkfifo(place / "pipe")
    _ = (place / "ok.txt").write_text("fine\n")

    assert read_within(place, "sub/a.txt") is None
    assert read_within(place, "pipe") is None
    assert read_within(place, "../outside/a.txt") is None
    found = read_within(place, "ok.txt")
    assert found is not None and found[0] == b"fine\n"


def test_a_read_through_a_link_is_never_recorded(tmp_path: Path):
    outside = tmp_path / "outside.txt"
    _ = outside.write_text("x\n")
    (tmp_path / "a.txt").symlink_to(outside)
    reads = FileReads()

    reads.saw("c", tmp_path, "a.txt", "/home/agent/session/a.txt", content_hash(b"x\n"))

    assert reads.last("c", tmp_path / "a.txt") is None


async def test_a_file_the_agents_command_changed_raises_no_notice(tmp_path: Path):
    reads, target = _seen(tmp_path, "one\n")
    reads.changed_by_agent("c", [target])
    _touch_later(target, "two\n")

    assert await reads.outside_changes_notice("c") is None


async def test_the_notice_says_who_changed_each_file(tmp_path: Path):
    writes = GuestWrites()
    guest = await watched(writes, "k", (Bind(str(tmp_path), "/home/agent/session", False),))
    reads = FileReads()
    for name in ("theirs.txt", "mine.txt"):
        _ = (tmp_path / name).write_text("one\n")
        reads.saw(
            "c",
            tmp_path,
            name,
            f"/home/agent/session/{name}",
            content_hash(b"one\n"),
            seq=writes.seq(),
        )

    _touch_later(tmp_path / "theirs.txt", "the operator's\n")
    _touch_later(tmp_path / "mine.txt", "a background job's\n")
    guest.wrote("/home/agent/session/mine.txt")
    notice = await reads.outside_changes_notice("c", writes)

    assert notice is not None
    operator, _, processes = notice.partition("Processes you started")
    assert operator.startswith("The operator changed") and "theirs.txt" in operator
    assert "mine.txt" in processes and "theirs.txt" not in processes


async def test_without_the_write_log_the_notice_names_either(tmp_path: Path):
    reads, target = _seen(tmp_path, "one\n")
    _touch_later(target, "two\n")
    notice = await reads.outside_changes_notice("c")
    assert notice is not None and "by the operator or by a process you started" in notice
