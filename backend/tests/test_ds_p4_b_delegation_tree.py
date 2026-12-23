"""The delegation tree as one map: its walks, and that an operation reads it once however
deep it goes."""

from __future__ import annotations

import asyncio
from collections.abc import Generator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import FastAPI
from sqlalchemy import Engine, event

from harness.manifests._subagent_tree import Settling, working_children
from models.subagent import SubagentRecord
from routes.deps import app_state
from runs import Run, RunRegistry
from services.delegation_tree import DelegationTree, ThreadTree
from services.subagents import SubagentUnavailableError

from ._helpers import client_app
from .test_subagents_launch import launcher_of, records_of

OWNER = "operator"
START = datetime(2026, 1, 1, tzinfo=UTC)

_COUNTING: ContextVar[bool] = ContextVar("counting", default=False)


def _row(child: str, parent: str, minute: int = 0, *, root: str = "root") -> SubagentRecord:
    return SubagentRecord(
        id=f"id-{child}",
        owner_id=OWNER,
        parent_conversation_id=parent,
        root_conversation_id=root,
        child_conversation_id=child,
        run_id=f"run-{child}",
        spec_name="explorer",
        handle=child,
        task_enc="",
        started_at=START + timedelta(minutes=minute),
    )


def _threads(rows: list[SubagentRecord]) -> list[str]:
    return [row.child_conversation_id for row in rows]


async def _record(
    app: FastAPI, child: str, parent: str, root: str, *, owner_id: str = OWNER
) -> None:
    # The startup pass closes live rows with no run, so it has to be over first.
    startup = [task for task in asyncio.all_tasks() if task.get_name() == "subagent-reconcile"]
    _ = await asyncio.gather(*startup)
    await records_of(app).record(
        subagent_id=f"id-{child}",
        owner_id=owner_id,
        parent_conversation_id=parent,
        root_conversation_id=root,
        depth=1,
        child_conversation_id=child,
        run_id=f"run-{child}",
        parent_run_id=None,
        spec_name="explorer",
        handle=child,
        task="look",
        workspace_policy="shared",
        workspace_key=None,
        delegation_id=None,
    )


async def _chain(app: FastAPI, depth: int) -> list[str]:
    """``root`` with one agent below another, ``depth`` of them."""
    agents = [f"a{n}" for n in range(1, depth + 1)]
    for parent, child in zip(["root", *agents], agents, strict=False):
        await _record(app, child, parent, "root")
    return agents


@contextmanager
def _record_reads(engine: Engine) -> Generator[list[str]]:
    """The queries the block makes of the sub-agent register, leaving out those of the app's
    background tasks, which run in contexts of their own."""
    seen: list[str] = []

    def note(_conn: object, _cursor: object, statement: str, *_rest: object) -> None:
        if (
            _COUNTING.get()
            and statement.startswith("SELECT")
            and "FROM subagent_records" in statement
        ):
            seen.append(statement)

    event.listen(engine, "before_cursor_execute", note)
    counting = _COUNTING.set(True)
    try:
        yield seen
    finally:
        _COUNTING.reset(counting)
        event.remove(engine, "before_cursor_execute", note)


class TestTheMap:
    def test_it_walks_up_nearest_first_to_a_root_with_no_record(self):
        tree = DelegationTree.from_rows([_row("a", "root"), _row("b", "a"), _row("c", "b")])
        assert tree.parent_of("c") == "b"
        assert tree.parent_of("root") is None
        assert tree.ancestors("c") == ["b", "a", "root"]
        assert tree.root_of("c") == tree.root_of("root") == "root"
        assert "root" not in tree.by_id

    def test_a_thread_is_neither_above_itself_nor_above_its_siblings(self):
        tree = DelegationTree.from_rows([_row("a", "root"), _row("b", "root"), _row("c", "a")])
        assert tree.is_above("a", "c")
        assert tree.is_above("root", "c")
        assert not tree.is_above("c", "a")
        assert not tree.is_above("a", "a")
        assert not tree.is_above("b", "c")

    def test_it_walks_down_each_branch_before_the_next(self):
        tree = DelegationTree.from_rows(
            [_row("a", "root", 1), _row("b", "root", 2), _row("a1", "a", 3), _row("a2", "a", 4)]
        )
        assert _threads(tree.descendants("root")) == ["a", "a1", "a2", "b"]
        assert _threads(tree.newest_below("root")) == ["a2", "a1", "b", "a"]
        assert tree.descendants("b") == []

    def test_a_cycle_ends_every_walk(self):
        tree = DelegationTree.from_rows([_row("a", "b"), _row("b", "a"), _row("c", "a")])
        assert tree.ancestors("c") == ["a", "b"]
        assert tree.ancestors("a") == ["b"]
        assert tree.root_of("c") == "b"
        assert sorted(_threads(tree.descendants("a"))) == ["a", "b", "c"]

    def test_an_agent_launched_outside_a_thread_heads_its_tree(self):
        tree = DelegationTree.from_rows([_row("a", "", root=""), _row("b", "a", root="a")])
        assert tree.root_of("b") == "a"
        assert tree.ancestors("a") == []

    def test_a_thread_whose_parent_is_gone_is_the_top(self):
        tree = ThreadTree.from_links({"a": "gone", "b": "a", "c": None})
        assert tree.root_of("b") == "a"
        assert tree.root_of("a") == "a"
        assert tree.root_of("c") == "c"


class TestTheStore:
    @pytest.mark.parametrize("depth", [1, 6])
    async def test_everything_below_a_thread_takes_one_query(self, depth: int):
        async with client_app() as (_client, app):
            agents = await _chain(app, depth)
            with _record_reads(app_state(app).db_engine) as reads:
                from_the_top = await records_of(app).descendants("root", OWNER)
            assert _threads(from_the_top) == agents[::-1]
            assert len(reads) == 1

    async def test_an_agent_in_the_middle_finds_the_whole_tree(self):
        async with client_app() as (_client, app):
            _ = await _chain(app, 4)
            await _record(app, "other", "elsewhere", "elsewhere")
            await _record(app, "theirs", "root", "root", owner_id="someone")
            tree = await records_of(app).tree_of("a2", OWNER)
            assert list(tree.by_id) == ["a1", "a2", "a3", "a4"]
            assert _threads(tree.descendants("a2")) == ["a3", "a4"]

    async def test_a_row_with_no_root_is_found_by_its_parent(self):
        async with client_app() as (_client, app):
            await _record(app, "old", "root", "")
            await _record(app, "new", "old", "root")
            records = records_of(app)
            assert _threads(await records.descendants("root", OWNER)) == ["new", "old"]
            assert _threads(await records.descendants("old", OWNER)) == ["new"]

    async def test_an_agent_launched_outside_a_thread_keeps_what_it_spawned(self):
        async with client_app() as (_client, app):
            await _record(app, "head", "", "")
            await _record(app, "under", "head", "head")
            records = records_of(app)
            assert _threads(await records.descendants("head", OWNER)) == ["under"]
            assert _threads(await records.descendants("", OWNER)) == ["under", "head"]


class TestTheOperations:
    async def test_the_agents_still_at_work_take_one_query(self):
        async with client_app() as (_client, app):
            agents = await _chain(app, 5)
            runs = app_state(app).runs
            _ = runs.inbox(agents[-1], OWNER).enqueue("a note", source="agent", sender="root")
            with _record_reads(app_state(app).db_engine) as reads:
                working = await _working(app, runs, "root")
            assert _threads(working) == ["a1"]
            assert len(reads) == 1

    async def test_rows_in_a_cycle_have_nobody_at_work(self):
        async with client_app() as (_client, app):
            await _record(app, "a", "b", "a")
            await _record(app, "b", "a", "a")
            assert await _working(app, app_state(app).runs, "a") == []

    async def test_a_stop_reads_the_tree_once_after_the_callers_own_row(self):
        async with client_app() as (_client, app):
            _ = await _chain(app, 6)
            stopped = await launcher_of(app).stop(OWNER, "root", "a5")
            assert stopped.handles == ["a5", "a6"]
            with _record_reads(app_state(app).db_engine) as reads:
                with pytest.raises(SubagentUnavailableError, match="not yours to stop"):
                    _ = await launcher_of(app).stop(OWNER, "a5", "a4")
            assert len(reads) == 2

    async def test_a_caller_outside_a_thread_stops_its_agent_and_those_below(self):
        async with client_app() as (_client, app):
            await _record(app, "head", "", "")
            await _record(app, "under", "head", "head")
            stopped = await launcher_of(app).stop(OWNER, "", "head")
            assert stopped.handles == ["head", "under"]

    async def test_a_recipient_is_placed_with_the_query_that_finds_it(self):
        async with client_app() as (_client, app):
            _ = await _chain(app, 6)
            with _record_reads(app_state(app).db_engine) as reads:
                above = await launcher_of(app).recipient(OWNER, "a6", "a1")
            assert above.upward
            assert len(reads) == 2
            assert not (await launcher_of(app).recipient(OWNER, "a1", "a6")).upward

    async def test_a_thread_whose_parent_is_gone_heads_its_own_family(self):
        async with client_app() as (_client, app):
            store = app_state(app).conversations
            orphan = await store.create_conversation(OWNER, parent_id="gone")
            child = await store.create_conversation(OWNER, parent_id=orphan)
            assert await store.family_ids(child) == {orphan, child}
            assert await store.set_private(orphan, True) == {orphan, child}
            assert await store.family_ids("nobody") == set()


async def _working(app: FastAPI, runs: RunRegistry, thread: str) -> list[SubagentRecord]:
    def reports(_run: Run, _row: SubagentRecord) -> bool:
        return True

    return await working_children(
        records_of(app), runs, thread, OWNER, settling=Settling(), reports=reports
    )
