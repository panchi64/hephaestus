"""What a file's row has to hold for this app to read it back.

A list screen reads every row at once, so one that holds something its reader can't parse
takes the whole screen down with it. Such a row is refused before it is written. The shape of
a JSON column comes from its model (``codec``); this covers text that has a structure of its
own, and names that become folders.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from datetime import datetime
from pathlib import PurePosixPath

from pydantic import TypeAdapter
from pydantic_ai_harness.planning import PlanItem

from core.serde import as_utc, parse_json
from services.agents.files import normalize_agent_name
from services.calendar.recurrence import expand, parse_zone
from services.conversations.projection import MESSAGE
from services.projects.slugs import slug_for
from services.shapes import as_dict, as_list
from services.skills.bundle import NAME_MAX_CHARS, NAME_PATTERN

type _Row = Mapping[str, object]

_NAMES = TypeAdapter(list[str])
_TASKS = TypeAdapter(list[PlanItem])


def check_row(entity: str, row: _Row) -> None:
    """Raise ``ValueError`` or ``TypeError`` when ``row``, opened, holds what this app
    couldn't read back."""
    for column, read in _TEXTS.get(entity, {}).items():
        text = row.get(column)
        if text is None:
            continue
        if not isinstance(text, str):
            raise TypeError(f"{entity}.{column} is text")
        _ = read(text)
    if entity in ("CalendarEvent", "CalendarOverride"):
        _check_event(row)


def _json(text: str) -> None:
    _ = parse_json(text)


def _plan(text: str) -> None:
    if as_dict(parse_json(text)) is None:
        raise TypeError("a plan is an object")


def _tool_list(text: str) -> None:
    if text and as_list(parse_json(text)) is None:
        raise TypeError("a skill's tools are a list")


def _same(normal: Callable[[str], str]) -> Callable[[str], None]:
    """A name already in the form this app gives it."""

    def read(text: str) -> None:
        if normal(text) != text:
            raise ValueError("a name isn't in the form this app makes")

    return read


def _skill_name(text: str) -> None:
    if len(text) > NAME_MAX_CHARS or NAME_PATTERN.fullmatch(text) is None:
        raise ValueError("not a skill's name")


def _inside(text: str) -> None:
    path = PurePosixPath(text)
    if not path.parts or path.is_absolute() or ".." in path.parts or "\\" in text or "\0" in text:
        raise ValueError("a bundle's file is outside it")


#: Each reads the text the way its owner does, so nothing the app reads today is refused.
_TEXTS: Mapping[str, Mapping[str, Callable[[str], object]]] = {
    "Agent": {
        "name": _same(normalize_agent_name),
        "tools_allow_json": _NAMES.validate_json,
        "tools_deny_json": _NAMES.validate_json,
    },
    "ConversationPlan": {"plan_enc": _plan},
    "ConversationTaskList": {"items_enc": _TASKS.validate_json},
    "Message": {"blob": MESSAGE.validate_json},
    # A project from before slugs has an empty one.
    "Project": {"slug": _same(lambda slug: slug and slug_for(slug, ()))},
    "Skill": {
        "name": _skill_name,
        "allowed_tools_json": _tool_list,
        "metadata_json_enc": _json,
        "extras_json_enc": _json,
    },
    "SkillFile": {"relpath": _inside},
    "SubagentRecord": {"earlier_reports_enc": _NAMES.validate_json},
}


def _check_event(row: _Row) -> None:
    """Read an event, or one changed date of it, as the calendar does, over a window that walks
    none of its series."""
    start, end = row["starts_at"], row["ends_at"]
    original = row.get("original_start", start)
    zone, rule = row.get("timezone", "UTC"), row.get("rrule")
    exdates = _NAMES.validate_python(row.get("exdates", []))
    if not isinstance(start, datetime) or not isinstance(end, datetime):
        raise TypeError("an event has a start and an end")
    if not isinstance(original, datetime):
        raise TypeError("a changed date names the one it stands in for")
    if not isinstance(zone, str) or not (rule is None or isinstance(rule, str)):
        raise TypeError("an event's zone and rule are text")
    all_day = bool(row.get("all_day"))
    try:
        for moment in (start, end, original, *map(datetime.fromisoformat, exdates)):
            _ = as_utc(moment).astimezone(parse_zone(zone))
        _ = expand(
            starts_at=start,
            ends_at=end,
            timezone=zone,
            all_day=all_day,
            rrule=rule,
            exdates=exdates,
            window_start=start,
            window_end=start,
        )
    except OverflowError as exc:
        raise ValueError("an event is outside the calendar") from exc
