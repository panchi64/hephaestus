"""Which occurrences stay cancelled when a series, or the server's copy of one, changes."""

from __future__ import annotations

import random
from collections.abc import Callable, Hashable
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from itertools import islice
from zoneinfo import ZoneInfo

import pytest

from services.calendar.cancellations import (
    Series,
    carry_cancellations,
    carry_until,
    counterparts,
    merge_server_cancellations,
)
from services.calendar.recurrence import cancelled_instants

MADRID = "Europe/Madrid"


def _at(month: int, day: int, hour: int = 9, minute: int = 0, *, zone: str = MADRID) -> datetime:
    return datetime(2026, month, day, hour, minute, tzinfo=ZoneInfo(zone)).astimezone(UTC)


def _series(rrule: str, *start: int, zone: str = MADRID) -> Series:
    month, day, *time = start
    return Series(_at(month, day, *time, zone=zone), zone, all_day=False, rrule=rrule)


WEEKDAYS = "FREQ=WEEKLY;BYDAY=MO,TU,WE,TH,FR"


@pytest.mark.parametrize(
    ("old", "cancelled", "new", "expected"),
    [
        # The series now begins on a later one of its own dates.
        (_series("FREQ=WEEKLY", 6, 1), (6, 8), _series("FREQ=WEEKLY", 6, 15), None),
        (_series("FREQ=WEEKLY", 6, 1), (6, 22), _series("FREQ=WEEKLY", 6, 15), (6, 22)),
        (_series(WEEKDAYS, 6, 1), (6, 2), _series(WEEKDAYS, 6, 3), None),
        (_series(WEEKDAYS, 6, 1), (6, 10), _series(WEEKDAYS, 6, 3, 8), (6, 10, 8)),
        # Or on an earlier date, from which it reaches the old ones.
        (_series("FREQ=WEEKLY", 6, 8), (6, 15), _series("FREQ=WEEKLY", 6, 1), (6, 15)),
        # Every occurrence moves.
        (_series("FREQ=WEEKLY", 6, 1), (6, 8), _series("FREQ=WEEKLY", 6, 2), (6, 9)),
        (_series("FREQ=MONTHLY", 1, 30), (4, 30), _series("FREQ=MONTHLY", 2, 1), (4, 1)),
        (_series("FREQ=DAILY", 6, 1, 23, 30), (6, 10, 23, 30), _series("FREQ=DAILY", 6, 2, 0, 30),
         (6, 11, 0, 30)),
        # The rule changes too.
        (_series("FREQ=WEEKLY", 6, 1), (6, 8), _series("FREQ=WEEKLY;BYDAY=TU", 6, 2), (6, 9)),
        (_series("FREQ=MONTHLY", 1, 5), (4, 5), _series("FREQ=MONTHLY;BYMONTHDAY=6", 1, 6),
         (4, 6)),
        (_series("FREQ=WEEKLY;BYDAY=MO", 6, 1), (6, 8), _series("FREQ=WEEKLY;BYDAY=TU", 6, 2),
         (6, 9)),
        (_series("FREQ=WEEKLY;BYDAY=MO", 6, 1), (6, 8), _series("FREQ=WEEKLY;BYDAY=MO,WE", 6, 1),
         (6, 8)),
        (_series("FREQ=WEEKLY;BYDAY=MO,WE", 6, 1), (6, 3),
         _series("FREQ=WEEKLY;BYDAY=MO,FR", 6, 1), None),
        (_series("FREQ=DAILY", 6, 1), (6, 2), _series("FREQ=WEEKLY", 6, 1), None),
        (_series("FREQ=WEEKLY", 6, 1), (6, 8), _series("FREQ=WEEKLY;UNTIL=20260901", 6, 1, 10),
         (6, 8, 10)),
        # Several a day: matched by their times.
        (_series("FREQ=DAILY;BYHOUR=9,15", 6, 1), (6, 2, 9),
         _series("FREQ=DAILY;BYHOUR=9,15", 6, 1, 15), (6, 2, 9)),
        (_series("FREQ=HOURLY;INTERVAL=5", 6, 1), (6, 1, 19),
         _series("FREQ=HOURLY;INTERVAL=5", 6, 1, 10), (6, 1, 20)),
    ],
)  # fmt: skip
def test_a_cancelled_date_follows_its_occurrence(
    old: Series, cancelled: tuple[int, ...], new: Series, expected: tuple[int, ...] | None
):
    carried = carry_cancellations([_at(*cancelled).isoformat()], old, new)
    assert carried == ([_at(*expected).isoformat()] if expected else [])


def test_the_same_instants_on_a_far_zones_clock_keep_their_cancellations():
    old = _series("FREQ=DAILY", 6, 1, 8, zone="Pacific/Auckland")
    new = Series(old.at, "America/Los_Angeles", all_day=False, rrule="FREQ=DAILY")
    cancelled = [_at(6, 10, 8, zone="Pacific/Auckland").isoformat()]
    assert carry_cancellations(cancelled, old, new) == cancelled


_DAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")


def _random_rule(rng: random.Random) -> str:
    interval = rng.choice([1, 1, 1, 2, 3])
    days = ",".join(rng.sample(_DAYS, rng.randint(1, 5)))
    month_days = ",".join(map(str, rng.sample(range(1, 32), rng.randint(1, 3))))
    rule = rng.choice(
        [
            "FREQ=DAILY",
            "FREQ=DAILY;BYHOUR=9,15",
            "FREQ=HOURLY;INTERVAL=7",
            "FREQ=WEEKLY",
            f"FREQ=WEEKLY;BYDAY={days}",
            "FREQ=MONTHLY",
            f"FREQ=MONTHLY;BYMONTHDAY={month_days}",
            "FREQ=MONTHLY;BYDAY=2TU",
            "FREQ=MONTHLY;BYDAY=MO,TU;BYSETPOS=-1",
        ]
    )
    if "INTERVAL" not in rule and interval > 1:
        rule += f";INTERVAL={interval}"
    return rule + rng.choice(["", "", ";COUNT=20", ";UNTIL=20270301T000000Z"])


def _random_move(rng: random.Random, series: Series) -> Series:
    wall = series.at.astimezone(series.zone).replace(tzinfo=None)
    zone = rng.choice([MADRID, MADRID, "America/Los_Angeles", "Pacific/Auckland"])
    if rng.random() < 0.2:
        return Series(series.at, zone, all_day=False, rrule=series.rrule)
    wall += timedelta(
        days=rng.choice([0, 1, -1, 7, -7, 14, rng.randint(-60, 60)]),
        minutes=rng.choice([0, 0, 30, -90, rng.randint(-900, 900)]),
    )
    at = wall.replace(tzinfo=ZoneInfo(zone)).astimezone(UTC)
    return Series(at, zone, all_day=False, rrule=series.rrule)


def _agree(
    old: list[datetime],
    new: list[datetime],
    gone: set[datetime],
    still: set[datetime],
    key: Callable[[int, datetime], Hashable],
) -> bool:
    """Whether every occurrence of ``new`` is cancelled exactly when the one of ``old`` with
    the same key was, and never when there is none."""
    was = {key(n, start): start.astimezone(UTC) in gone for n, start in enumerate(old)}
    return all(
        (start.astimezone(UTC) in still) == was.get(key(n, start), False)
        for n, start in enumerate(new)
    )


@pytest.mark.parametrize("seed", range(20))
def test_a_move_cancels_and_revives_nothing_by_either_correspondence(seed: int):
    """Occurrences correspond by date (by time, when several share one) or by number. Under
    one of the two, throughout the series, each keeps its state."""
    rng = random.Random(seed)
    for _ in range(60):
        zone = rng.choice([MADRID, "America/Los_Angeles"])
        start = _at(rng.randint(1, 12), rng.randint(1, 28), rng.randint(4, 23), zone=zone)
        old = Series(start, zone, all_day=False, rrule=_random_rule(rng))
        new = _random_move(rng, old)
        was, now = list(islice(old.starts(), 400)), list(islice(new.starts(), 400))
        gone = {s.astimezone(UTC) for s in rng.sample(was[:15], min(len(was), rng.randint(1, 5)))}

        carried = carry_cancellations([s.isoformat() for s in gone], old, new)

        still = cancelled_instants(carried)
        assert len(carried) == len(still) <= len(gone)
        once = old.once_a_day

        def same_date(_n: int, s: datetime, once: bool = once) -> Hashable:
            return s.date() if once else s.replace(tzinfo=None)

        def same_number(n: int, _s: datetime) -> Hashable:
            return n

        assert _agree(was, now, gone, still, same_date) or _agree(
            was, now, gone, still, same_number
        ), (old, new, sorted(gone), carried)


def _until(value: str, *start: int, zone: str = MADRID, all_day: bool = False) -> Series:
    rule = f"FREQ=DAILY;UNTIL={value}"
    if all_day:
        return Series(datetime(2026, *start, tzinfo=UTC), "UTC", all_day=True, rrule=rule)
    return _series(rule, *start, zone=zone)


@pytest.mark.parametrize(
    ("old", "new", "until"),
    [
        # Later and earlier in the day. 09:00 in Madrid is 07:00 UTC in June.
        (_until("20260605T070000Z", 6, 1, 9), _until("", 6, 1, 15), "20260605T130000Z"),
        (_until("20260605T070000Z", 6, 1, 9), _until("", 6, 1, 7), "20260605T070000Z"),
        # It fell between two dates, and an earlier time would let one more in.
        (_until("20260605T060000Z", 6, 1, 9), _until("", 6, 1, 7), "20260604T050000Z"),
        # The clocks change on March 29, before the last date.
        (_until("20260330T070000Z", 3, 27, 9), _until("", 3, 27, 11), "20260330T090000Z"),
        # Another day, past midnight, and another zone.
        (_until("20260605T070000Z", 6, 1, 9), _until("", 6, 3, 10), "20260605T080000Z"),
        (_until("20260605T213000Z", 6, 1, 23, 30), _until("", 6, 2, 0, 30), "20260605T223000Z"),
        (_until("20260605T070000Z", 6, 1, 9), _until("", 6, 1, 9, zone="America/New_York"),
         "20260605T130000Z"),
        # To and from all-day.
        (_until("20260605T213000Z", 6, 1, 23, 30), _until("", 6, 1, all_day=True), "20260605"),
        (_until("20260606T030000Z", 6, 1, 20, zone="America/Los_Angeles"),
         _until("", 6, 1, all_day=True), "20260605"),
        (_until("20260605", 6, 1, all_day=True), _until("", 6, 1, 9), "20260605T070000Z"),
        (_until("20260605", 6, 1, all_day=True), _until("", 6, 3, all_day=True), "20260605"),
        # A date ends a timed series at that day's first moment, so June 4 is the last.
        (_until("20260605", 6, 1, 9), _until("", 6, 1, 15), "20260605"),
        (_until("20260605", 6, 1, 23, 30), _until("", 6, 2, 0, 30), "20260606"),
        # A floating time is read on the series' clock.
        (_until("20260605T090000", 6, 1, 9), _until("", 6, 1, 15), "20260605T150000"),
    ],
)  # fmt: skip
def test_a_moved_series_still_ends_on_its_last_date(old: Series, new: Series, until: str):
    new = replace(new, rrule=old.rrule)
    ended = replace(new, rrule=carry_until(old, new))
    assert ended.parts["UNTIL"] == until
    before, after = list(old.starts()), list(ended.starts())
    dropped = (after[0].date() - before[0].date()).days if len(after) < len(before) else 0
    assert len(after) == len(before) - dropped


def test_a_series_moved_past_its_last_date_moves_whole():
    old = _until("20260605T070000Z", 6, 1, 9)
    ended = carry_until(old, _until("20260605T070000Z", 6, 9, 9))
    assert ended == "FREQ=DAILY;UNTIL=20260613T070000Z"


@pytest.mark.parametrize("seed", range(10))
def test_a_moved_series_neither_loses_nor_gains_an_end(seed: int):
    rng = random.Random(seed)
    checked = 0
    for _ in range(60):
        rule = _random_rule(rng)
        rule = ";".join(p for p in rule.split(";") if not p.startswith(("COUNT", "UNTIL")))
        endless = _series(rule, rng.randint(1, 12), rng.randint(1, 28), rng.randint(4, 23))
        starts = list(islice(endless.starts(), 12))
        if len(starts) < 12:
            continue
        last = starts[rng.randint(0, 10)].astimezone(UTC)
        cut = last + timedelta(minutes=rng.choice([0, 0, 1, 200]))
        until = rng.choice([f"{cut:%Y%m%dT%H%M%SZ}", f"{cut.astimezone(endless.zone):%Y%m%d}"])
        old = replace(endless, rrule=f"{rule};UNTIL={until}")
        was = list(old.starts())
        new = _random_move(rng, old)
        unended = replace(new, rrule=rule)
        if not was:
            continue
        stands_for = counterparts({s.astimezone(UTC) for s in was}, old, unended)
        end = stands_for.get(was[-1].astimezone(UTC))
        if end is None:
            continue
        checked += 1
        ended = replace(new, rrule=carry_until(old, new))
        expected = [s for s in islice(unended.starts(), 400) if s <= end]
        assert list(ended.starts()) == expected, (old, new, ended.rrule)
    assert checked > 20


NINE = [_at(6, day).isoformat() for day in range(1, 11)]
DAILY = _series("FREQ=DAILY", 6, 1)


@pytest.mark.parametrize(
    ("local", "known", "server", "merged"),
    [
        # The server brought one back.
        ([2, 3], [2, 3], [3], [3]),
        # One was cancelled only here, and the server never had it.
        ([2, 3], [3], [3], [3, 2]),
        ([2, 3], [3], [], [2]),
        # The server cancelled the same date since.
        ([2], [], [2], [2]),
        # What the server had was never recorded, so every local one is kept.
        ([2, 3], None, [3], [3, 2]),
        ([], [], [4], [4]),
    ],
)
def test_the_server_decides_only_the_dates_it_has_carried(
    local: list[int], known: list[int] | None, server: list[int], merged: list[int]
):
    def stamps(days: list[int]) -> list[str]:
        return [NINE[day] for day in days]

    found = merge_server_cancellations(
        stamps(local), None if known is None else stamps(known), stamps(server), DAILY, DAILY
    )
    assert found == stamps(merged)


def test_a_cancellation_made_only_here_moves_with_the_servers_series():
    moved = _series("FREQ=DAILY", 6, 1, 14)
    assert merge_server_cancellations([_at(6, 4).isoformat()], [], [], DAILY, moved) == [
        _at(6, 4, 14).isoformat()
    ]
