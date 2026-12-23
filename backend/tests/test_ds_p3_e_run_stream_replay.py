"""``RunStream.replay`` finds what a client missed by its offset from the first seq held."""

from __future__ import annotations

import pytest

from runs import RunStream
from runs.events import AnswerDelta


def _stream(count: int, *, last_seq: int = 0) -> RunStream:
    stream = RunStream(last_seq)
    for index in range(count):
        _ = stream.emit(AnswerDelta(text=str(index)))
    return stream


@pytest.mark.parametrize(
    ("after_seq", "expected"),
    [(-1, [1, 2, 3]), (0, [1, 2, 3]), (1, [2, 3]), (2, [3]), (3, []), (9, [])],
)
def test_replay_from_a_new_stream(after_seq: int, expected: list[int]):
    assert [event.seq for event in _stream(3).replay(after_seq)] == expected


@pytest.mark.parametrize(
    ("after_seq", "expected"),
    [
        (0, [41, 42, 43]),
        (7, [41, 42, 43]),
        (40, [41, 42, 43]),
        (41, [42, 43]),
        (42, [43]),
        (43, []),
        (99, []),
    ],
)
def test_replay_from_a_stream_seeded_past_its_last_id(after_seq: int, expected: list[int]):
    assert [event.seq for event in _stream(3, last_seq=40).replay(after_seq)] == expected


def test_replay_of_a_seeded_stream_holding_nothing():
    assert RunStream(40).replay() == []
    assert RunStream(40).replay(12) == []


def test_replay_hands_back_a_list_of_its_own():
    stream = _stream(2)
    stream.replay().clear()
    assert len(stream.replay()) == 2


async def test_a_seeded_stream_resumes_a_subscriber_by_seq():
    stream = _stream(3, last_seq=40)
    stream.close()
    resumed = [event async for event in stream.subscribe(after_seq=41)]
    assert [(event.seq, event.body) for event in resumed] == [(43, AnswerDelta(text="12"))]
