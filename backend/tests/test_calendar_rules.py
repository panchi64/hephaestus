"""Reading and walking recurrence rules: what other apps write works, and nothing walks for long."""

from __future__ import annotations

import ast
import random
import time
from collections.abc import Generator
from contextlib import contextmanager
from datetime import UTC, datetime, timedelta
from itertools import islice
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from dateutil.rrule import rrulestr

from services.calendar.edits import edited
from services.calendar.ics import read_ics
from services.calendar.rules import (
    MAX_STEPS,
    Rule,
    accept_rule,
    canonical_rrule,
    parse_rule,
    rule_parts,
)
from services.calendar.views import EventView

BACKEND = Path(__file__).resolve().parents[1]
MADRID = ZoneInfo("Europe/Madrid")
NINE = datetime(2026, 6, 1, 9, tzinfo=MADRID)


@contextmanager
def _soon(seconds: float = 5) -> Generator[None]:
    # Processor time, which a busy machine doesn't stretch.
    began = time.process_time()
    yield
    assert time.process_time() - began < seconds


@pytest.mark.parametrize(
    ("rule", "days"),
    [
        ("freq=weekly;byday=mo,we;", [(6, 1), (6, 3), (6, 8)]),
        ("RRULE:FREQ=DAILY", [(6, 1), (6, 2), (6, 3)]),
        (" FREQ=WEEKLY;WKST=SU;INTERVAL=2;BYDAY=MO ", [(6, 1), (6, 15), (6, 29)]),
        ("FREQ=MONTHLY;BYDAY=MO,TU,WE,TH,FR;BYSETPOS=-1", [(6, 30), (7, 31), (8, 31)]),
        ("FREQ=MONTHLY;BYDAY=+2TU", [(6, 9), (7, 14), (8, 11)]),
        ("FREQ=YEARLY;BYMONTH=9;BYDAY=1MO", [(9, 7), (9, 6), (9, 4)]),
        ("FREQ=DAILY;BYDAY=SA,SU;COUNT=2", [(6, 6), (6, 7)]),
        ("FREQ=DAILY;BYMONTHDAY=-1", [(6, 30), (7, 31), (8, 31)]),
        ("FREQ=YEARLY;UNTIL=99991231", [(6, 1), (6, 1), (6, 1)]),
    ],
)
def test_what_calendar_apps_write_works(rule: str, days: list[tuple[int, int]]):
    accept_rule(rule, NINE, all_day=False)
    # Stored, it is the same rule.
    for text in (rule, canonical_rrule(rule)):
        starts = list(islice(parse_rule(text, NINE, all_day=False).starts(), 3))
        assert [(start.month, start.day) for start in starts] == days
        assert all(start.hour == 9 for start in starts)


@pytest.mark.parametrize("seed", range(40))
def test_the_dates_are_those_dateutil_gives(seed: int):
    rng = random.Random(seed)
    freq = rng.choice(["HOURLY", "MINUTELY", "DAILY", "DAILY", "WEEKLY", "MONTHLY"])
    rule = [f"FREQ={freq}", f"INTERVAL={rng.choice([1, 1, 2, 5])}"]
    if rng.random() < 0.6:
        rule.append(f"BYDAY={','.join(rng.sample(['MO', 'TU', 'WE', 'TH', 'SA'], 3))}")
    if rng.random() < 0.4:
        rule.append("BYMONTH=" + rng.choice(["6,7", "8", "12,1,2"]))
    if freq != "WEEKLY" and rng.random() < 0.4:
        rule.append("BYMONTHDAY=" + rng.choice(["1,2,3,15", "-1,-2,-5,10"]))
    if rng.random() < 0.5:
        rule.append("BYHOUR=" + rng.choice(["9,15", "0,1,2,3,4,5,6,7,8,9"]))
    if rng.random() < 0.5:
        rule.append("BYMINUTE=0,30")
    if rng.random() < 0.4:
        rule.append(f"COUNT={rng.randint(1, 60)}")
    rng.shuffle(rule)
    text = ";".join(rule)
    until = NINE + timedelta(days=90)
    expected = rrulestr(text, dtstart=NINE).between(NINE, until, inc=True)
    assert Rule(rule_parts(text), NINE).between(NINE, until) == expected


@pytest.mark.parametrize(
    "rule",
    [
        # What the text says could differ from what is walked.
        "RRULE:RRULE:FREQ=SECONDLY",
        "FREQ=DAILY;FREQ=SECONDLY",
        "FREQ=DAILY;INTERVAL=1;INTERVAL=0",
        "FREQ=DAILY; INTERVAL=0",
        "FREQ =SECONDLY",
        "FREQ=DAILY\nRRULE:FREQ=SECONDLY",
        "FREQ=DAILY\u2028RRULE:FREQ=SECONDLY",
        "FREQ=DAILY RRULE:FREQ=SECONDLY",
        "DTSTART:10010101T000000\nRRULE:FREQ=HOURLY",
        "RDATE:20260601T090000",
        "INTERVAL=2",
        "FREQ=",
        "FREQ=DAILY;;COUNT=2",
        "FREQ=DAILY;X-FREQ=SECONDLY",
        "FREQ=DAILY;BYEASTER=1",
        "FREQ=DAILY;BYWEEKDAY=MO",
        "FREQ=DAILY;INTERVAL=0",
        "FREQ=DAILY;INTERVAL=-1",
        "FREQ=DAILY;INTERVAL=\u0661",
        "FREQ=DAILY;COUNT=" + "9" * 5000,
        "FREQ=WEEKLY;BYDAY=" + "MO," * 5_000_000 + "MO",
        # Much to walk, and little or nothing to show for it.
        "FREQ=SECONDLY",
        "FREQ=SECONDLY;BYSETPOS=1;BYMONTH=2",
        "FREQ=MINUTELY;BYSETPOS=60;BYHOUR=1",
        "FREQ=HOURLY;BYYEARDAY=366",
        "FREQ=SECONDLY;COUNT=1;BYMONTH=2;BYMONTHDAY=30",
        "FREQ=MINUTELY;INTERVAL=3;BYMONTH=2;BYMONTHDAY=30",
        "FREQ=HOURLY;BYMONTH=2;BYMONTHDAY=30",
        "FREQ=HOURLY;INTERVAL=168;BYDAY=TU",
        "FREQ=DAILY;BYMONTH=2;BYMONTHDAY=30",
        "FREQ=WEEKLY;BYMONTH=2;BYMONTHDAY=30",
        "FREQ=MONTHLY;BYMONTH=2;BYMONTHDAY=30;UNTIL=20270101",
        "FREQ=MONTHLY;BYDAY=MO;BYSETPOS=32",
        "FREQ=WEEKLY;BYDAY=MO;BYSETPOS=2",
        "FREQ=WEEKLY;BYDAY=MO;BYSETPOS=" + ",".join(["2"] * 1900),
        "FREQ=WEEKLY;BYDAY=MO;BYSETPOS=" + ",".join(map(str, range(2, 367))),
        "FREQ=YEARLY;BYDAY=MO;BYSETPOS=" + ",".join(["366"] * 900),
        "FREQ=MONTHLY;BYMONTH=2;BYMONTHDAY=30;BYDAY={nth}",
        "FREQ=MONTHLY;BYDAY=6MO",
        # dateutil fails while it walks this one.
        "FREQ=YEARLY;BYMONTH=12;BYDAY=53MO",
        # A daily rule, or a yearly one, that repeats every second.
        "FREQ=DAILY;BYHOUR={h};BYMINUTE={m};BYSECOND={m}",
        "FREQ=YEARLY;BYDAY=MO,TU,WE;BYHOUR={h};BYMINUTE={m};BYSECOND={m}",
        "FREQ=MONTHLY;COUNT=9;BYDAY=MO;BYSETPOS=1;BYHOUR={h};BYMINUTE={m};BYSECOND={m}",
    ],
)
def test_a_rule_that_is_not_plain_or_too_much_to_walk_is_refused_soon(rule: str):
    hours, minutes = (",".join(map(str, range(top))) for top in (24, 60))
    weekdays = ",".join(f"{n}{day}" for n in range(1, 6) for day in ("MO", "TU", "WE", "TH", "FR"))
    text = rule.replace("{h}", hours).replace("{m}", minutes).replace("{nth}", weekdays)
    with _soon(), pytest.raises(ValueError):
        accept_rule(text, NINE, all_day=False)
    with _soon(), pytest.raises(ValueError):
        accept_rule(canonical_rrule(text), NINE, all_day=False)


def test_a_walk_counts_its_steps_and_not_its_dates():
    parts = rule_parts("FREQ=SECONDLY;BYMONTH=1")
    with _soon(), pytest.raises(ValueError, match="too often"):
        _ = next(Rule(parts, NINE).starts())
    [first] = Rule(rule_parts("FREQ=SECONDLY;BYMINUTE=0,1"), NINE).between(NINE, NINE)
    assert first == NINE
    assert MAX_STEPS <= 1_000_000


def _zone(*lines: str, tzid: str = "Custom") -> str:
    held = "\n".join(lines)
    return (
        f"BEGIN:VCALENDAR\nBEGIN:VTIMEZONE\nTZID:{tzid}\nBEGIN:STANDARD\n"
        + f"DTSTART:16010101T000000\nTZOFFSETFROM:+0200\nTZOFFSETTO:+0100\n{held}\n"
        + "END:STANDARD\nEND:VTIMEZONE\nBEGIN:VEVENT\nUID:u\n"
        + f"DTSTART;TZID={tzid}:20260608T090000\nEND:VEVENT\nEND:VCALENDAR\n"
    )


YEARLY = "RRULE:FREQ=YEARLY;BYDAY=-1SU;BYMONTH=10"


@pytest.mark.parametrize(
    "lines",
    [
        ("RRULE:FREQ=SECONDLY",),
        ("RRULE:FREQ=DAILY",),
        (YEARLY, "RRULE:FREQ=SECONDLY"),
        ("RRULE:FREQ=SECONDLY", YEARLY),
        (YEARLY, "EXRULE:FREQ=SECONDLY"),
        ("RRULE:FREQ=YEARLY;INTERVAL=0",),
        ("RRULE:FREQ=YEARLY;BYDAY=MO,TU,WE,TH,FR,SA,SU",),
        ("RRULE:FREQ=MONTHLY;BYHOUR=1,2,3;BYMINUTE=1,2,3",),
        ("RRULE:FREQ=YEARLY;BYMONTH=2;BYMONTHDAY=30",),
        # Ended, counted or thinned so as to look harmless from another start.
        ("RRULE:FREQ=YEARLY;BYDAY=MO,TU,WE,TH,FR,SA,SU;UNTIL=15000101T000000Z",),
        ("RRULE:FREQ=YEARLY;BYDAY=MO,TU,WE,TH,FR,SA,SU;COUNT=9",),
        ("RRULE:FREQ=YEARLY;INTERVAL=300;BYDAY=MO,TU,WE,TH,FR,SA,SU",),
        (YEARLY, "COMMENT:x\u2028RRULE:FREQ=SECONDLY"),
    ],
)
def test_a_zone_that_changes_its_clock_oddly_costs_only_the_events_in_it(lines: tuple[str, ...]):
    other = "BEGIN:VEVENT\nUID:other\nDTSTART:20260608T090000Z\nEND:VEVENT\nEND:VCALENDAR"
    with _soon():
        read = read_ics(_zone(*lines).replace("END:VCALENDAR", other))
    assert ([event.uid for event in read.events], read.unread) == (["other"], ["u"])


@pytest.mark.parametrize(
    "lines",
    [
        (YEARLY,),
        (f"{YEARLY};UNTIL=19961027T010000Z",),
        ("RDATE:19961027T030000",),
        (YEARLY, YEARLY),
    ],
)
def test_a_zone_as_other_apps_define_one_is_read(lines: tuple[str, ...]):
    [event] = read_ics(_zone(*lines)).events
    assert event.starts_at == datetime(2026, 6, 8, 8, tzinfo=UTC)


@pytest.mark.parametrize(
    "rule", ["FREQ=SECONDLY", "FREQ=SECONDLY;BYMONTH=2;BYMONTHDAY=30", "FREQ=HOURLY;BYSETPOS=9"]
)
def test_naming_a_date_does_not_walk_a_rule_that_is_too_much(rule: str):
    series = f"DTSTART;TZID=Europe/Madrid:20000101T090000\nRRULE:{rule}\nEXDATE:20260608T090000"
    date = "RECURRENCE-ID:20260608T090000\nDTSTART:20260608T100000Z"
    held = "".join(f"BEGIN:VEVENT\nUID:u\n{event}\nEND:VEVENT\n" for event in (series, date))
    with _soon():
        read = read_ics(f"BEGIN:VCALENDAR\n{held}END:VCALENDAR\n")
    assert read.unread and not any(event.overrides or event.exdates for event in read.events)


def test_an_event_whose_rule_has_grown_long_can_still_be_renamed():
    start = datetime(1990, 1, 1, tzinfo=UTC)
    event = EventView(
        id="e", calendar_id="c", uid="u", title="Beat", description=None, location=None,
        starts_at=start, ends_at=start, timezone="UTC", all_day=False, rrule="FREQ=HOURLY",
        exdates=[], created_at=start, updated_at=start,
    )  # fmt: skip
    with pytest.raises(ValueError, match="too often"):
        accept_rule("FREQ=HOURLY", start, all_day=False)
    assert edited(event, {"title": "Pulse"}).rrule == "FREQ=HOURLY"


def test_only_one_module_uses_dateutils_rules():
    """`rules.py` bounds what it walks, which only holds while nothing goes around it."""
    users: set[str] = set()
    for package in ("services", "tools", "routes", "agent", "harness", "models", "core"):
        for path in (BACKEND / package).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text())):
                names: list[str] = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [f"{node.module}.{alias.name}" for alias in node.names]
                if any(name.startswith("dateutil") and "rrule" in name for name in names):
                    users.add(str(path.relative_to(BACKEND)))
    assert users == {"services/calendar/rules.py"}
