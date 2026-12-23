"""The embedding reindex coordinator: heal counts, progress, model passthrough, degrade
paths."""

from __future__ import annotations

from collections.abc import Callable, Iterator
from typing import override

from core.exceptions import DegradedCapabilityError, NotFoundError
from services.embeddings import EmbeddingSpecSource, ProgressReport
from services.endpoint_spec import EndpointSpec
from services.reindex import (
    ChunkReembedder,
    EmbeddingReindexer,
    MemoryReembedder,
    MessageReindexer,
)

OWNER = "operator"
SPEC = EndpointSpec(base_url="http://x/v1", model="embed-m")


class _Registry(EmbeddingSpecSource):
    def __init__(self, *, spec: EndpointSpec | None = None, exc: Exception | None = None) -> None:
        self._spec: EndpointSpec | None = spec
        self._exc: Exception | None = exc

    @override
    async def resolve_embedding_spec(self, owner_id: str) -> EndpointSpec:
        if self._exc is not None:
            raise self._exc
        assert self._spec is not None
        return self._spec


class _Stage:
    """What one store embeds, and the running totals it reports on the way. ``stale`` is
    what it counts first, blank rows included."""

    def __init__(self, n: int = 0, *, stale: int | None = None, reports: tuple[int, ...] = ()):
        self.n: int = n
        self.stale: int = n if stale is None else stale
        self.reports: tuple[int, ...] = reports
        self.seen_model: str | None = None
        #: Called after each report, to read the status as it stood.
        self.watch: Callable[[], None] = lambda: None

    def run(self, model: str | None, on_progress: ProgressReport | None) -> int:
        self.seen_model = model
        assert on_progress is not None
        for embedded in (0, *self.reports):
            on_progress(embedded, self.n)
            self.watch()
        return self.n


class _Memory(_Stage, MemoryReembedder):
    @override
    async def count_stale(self, owner_id: str, *, current_model: str | None = None) -> int:
        return self.stale

    @override
    async def reembed(
        self,
        owner_id: str,
        *,
        current_model: str | None = None,
        batch_size: int = 64,
        on_progress: ProgressReport | None = None,
    ) -> int:
        return self.run(current_model, on_progress)


class _Convos(_Stage, MessageReindexer):
    @override
    async def count_stale(
        self, owner_id: str, *, current_model: str | None = None, include_private: bool = True
    ) -> int:
        assert not include_private
        return self.stale

    @override
    async def reindex_embeddings(
        self,
        owner_id: str,
        *,
        current_model: str | None = None,
        batch_size: int = 64,
        include_private: bool = True,
        on_progress: ProgressReport | None = None,
    ) -> int:
        return self.run(current_model, on_progress)


class _Chunks(_Stage, ChunkReembedder):
    @override
    async def count_stale(
        self, owner_id: str, *, current_model: str | None = None, include_private: bool = True
    ) -> int:
        assert not include_private
        return self.stale

    @override
    async def reembed(
        self,
        owner_id: str,
        source_id: str | None = None,
        *,
        source_kind: str | None = None,
        current_model: str | None = None,
        batch_size: int = 64,
        include_private: bool = True,
        on_progress: ProgressReport | None = None,
    ) -> int:
        return self.run(current_model, on_progress)


async def test_reindex_reports_counts_and_passes_current_model():
    mem, conv, chunks = _Memory(3), _Convos(5), _Chunks(7)
    reindexer = EmbeddingReindexer(_Registry(spec=SPEC), mem, conv, chunks)
    await reindexer.run(OWNER)

    status = reindexer.status()
    assert status.state == "done"
    assert status.memories == 3 and status.messages == 5 and status.chunks == 7
    # Every store is healed against the currently-resolved model (EMB-2).
    assert mem.seen_model == "embed-m" and conv.seen_model == "embed-m"
    assert chunks.seen_model == "embed-m"


async def _progress(*stages: _Stage) -> list[tuple[int, int]]:
    """Every ``(done, total)`` a poll could have read, the last once it is over."""
    mem, conv, chunks = stages
    assert isinstance(mem, _Memory) and isinstance(conv, _Convos) and isinstance(chunks, _Chunks)
    reindexer = EmbeddingReindexer(_Registry(spec=SPEC), mem, conv, chunks)
    seen: list[tuple[int, int]] = []

    def watch() -> None:
        status = reindexer.status()
        assert status.state == "running"
        seen.append((status.done, status.total))

    for stage in stages:
        stage.watch = watch
    await reindexer.run(OWNER)
    status = reindexer.status()
    return [*seen, (status.done, status.total)]


def _pairs(items: list[float]) -> Iterator[tuple[float, float]]:
    return zip(items, items[1:], strict=False)


async def test_progress_runs_through_the_stages_to_the_total():
    seen = await _progress(
        _Memory(2, reports=(2,)), _Convos(100, reports=(64, 100)), _Chunks(8, reports=(8,))
    )
    assert seen == [
        (0, 110),
        (2, 110),
        (2, 110),
        (66, 110),
        (102, 110),
        (102, 110),
        (110, 110),
        (110, 110),
    ]


async def test_progress_never_falls_whatever_the_count_got_wrong():
    # Three of the memories counted are blank; three messages were written since the count.
    seen = await _progress(
        _Memory(1, stale=4, reports=(1,)), _Convos(9, stale=6, reports=(5, 9)), _Chunks()
    )
    assert seen == [(0, 7), (1, 7), (1, 7), (6, 7), (7, 7), (7, 7), (7, 7)]
    shares = [done / total for done, total in seen]
    assert all(before <= after for before, after in _pairs(shares))


async def test_rows_an_embedder_that_stopped_left_are_never_counted_as_done():
    seen = await _progress(_Memory(), _Convos(1000, reports=(64,)), _Chunks(200))
    assert seen == [(0, 1200), (0, 1200), (64, 1200), (64, 1200), (64, 1200)]


async def test_blank_rows_alone_leave_nothing_to_do():
    assert (await _progress(_Memory(), _Convos(0, stale=20), _Chunks()))[-1] == (0, 0)


async def test_a_reindex_with_nothing_to_do_is_done_at_nothing():
    assert (await _progress(_Memory(), _Convos(), _Chunks()))[-1] == (0, 0)


async def test_reindex_degrades_when_no_embedder():
    reindexer = EmbeddingReindexer(
        _Registry(exc=DegradedCapabilityError("unset")), _Memory(), _Convos(), _Chunks()
    )
    await reindexer.run(OWNER)
    assert reindexer.status().state == "degraded"


async def test_reindex_degrades_when_endpoint_deleted():
    # A NotFoundError (the endpoint vanished mid-run) must reach a terminal state,
    # not leave the status stuck at 'running' so the UI spins forever.
    reindexer = EmbeddingReindexer(
        _Registry(exc=NotFoundError("gone")), _Memory(), _Convos(), _Chunks()
    )
    await reindexer.run(OWNER)
    assert reindexer.status().state == "degraded"
