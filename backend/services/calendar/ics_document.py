"""A calendar document as its lines, for changing some and keeping the rest byte for byte.

Each ``VEVENT`` is held twice: parsed, to read what it says, and as lines, to change them.
Serializing the parsed form instead would reorder, refold and drop what the parser can't read.
"""

from __future__ import annotations

import re
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from datetime import date

from icalendar import Event as IEvent
from icalendar import Timezone

from services.calendar.ics import read_components

# RFC 5545 breaks lines only at a newline; `str.splitlines` would also break at characters
# that may be inside a value.
_PHYSICAL_LINE = re.compile(r"[^\n]*\n|[^\n]+\Z")
# A name, its parameters, whose quoted parts may hold any separator, and the value.
_CONTENT = re.compile(r'([A-Za-z0-9-]+)((?:;[A-Za-z0-9-]+=(?:"[^"]*"|[^";:])*)*):(.*)', re.DOTALL)
_NAME = re.compile(r"([A-Za-z0-9-]+)[;:]")
_FOLD_OCTETS = 75


class SeriesMismatch(Exception):
    """The document doesn't hold what a change is about, or can't take it safely."""


@dataclass
class Line:
    """One content line as written, folds and line ending included."""

    raw: str

    @property
    def text(self) -> str:
        """The line unfolded, without its ending."""
        first, *rest = (part.rstrip("\r") for part in self.raw.removesuffix("\n").split("\n"))
        return first + "".join(part[1:] for part in rest)

    @property
    def name(self) -> str:
        """The name in capitals. Read apart from the rest, so a line whose parameters can't be
        read, as with an unbalanced quote, is still known for what it is."""
        found = _NAME.match(self.text)
        return found[1].upper() if found else ""

    @property
    def parts(self) -> tuple[str, str, str]:
        """The name in capitals, the parameters as written, each after a `;`, and the value."""
        found = _CONTENT.match(self.text)
        return (found[1].upper(), found[2], found[3]) if found else ("", "", "")


class EventLines:
    """One ``VEVENT``, its ``BEGIN`` and ``END`` included."""

    def __init__(self, ending: str) -> None:
        self.lines: list[Line] = []
        #: The event's own properties; an alarm's are not among them.
        self.own: list[Line] = []
        self.component: IEvent = IEvent()
        self.changed: bool = False
        self.removed: bool = False
        self._ending: str = ending

    def named(self, name: str) -> list[Line]:
        return [line for line in self.own if line.name == name]

    def write(self, name: str, *contents: tuple[str, str], after: str = "DTSTART") -> None:
        """Make ``contents``, each the parameters and the value, all the event's ``name``
        lines. They take the place of the present ones, or go behind the ``after`` line."""
        present = self.named(name)
        if [line.parts[1:] for line in present] == list(contents):
            return
        fresh = [
            Line(_folded(f"{name}{params}:{value}", self._ending)) for params, value in contents
        ]
        anchor = (present or self.named(after) or self.lines)[0]
        replaced = {id(line) for line in present}
        for lines in (self.lines, self.own):
            at = next((n for n, line in enumerate(lines) if line is anchor), -1)
            lines[at + 1 : at + 1] = fresh
            lines[:] = [line for line in lines if id(line) not in replaced]
        self.changed = True

    def add(self, name: str, params: str, value: str) -> None:
        """Add one more ``name`` line behind the last of the event's repetition lines."""
        anchor = [line for line in self.own if line.name in ("DTSTART", "RRULE", "EXDATE")][-1]
        line = Line(_folded(f"{name}{params}:{value}", self._ending))
        for lines in (self.lines, self.own):
            at = next(n for n, each in enumerate(lines) if each is anchor)
            lines.insert(at + 1, line)
        self.changed = True

    def remove(self) -> None:
        self.removed, self.changed = True, False

    def copy_without(self, names: Collection[str]) -> EventLines:
        """An event of its own with the same lines, but none of the event's ``names`` lines."""
        dropped = {id(line) for line in self.own if line.name in names}
        copy = EventLines(self._ending)
        copy.lines = [line for line in self.lines if id(line) not in dropped]
        copy.own = [line for line in self.own if id(line) not in dropped]
        copy.component = self.component
        return copy


class Document:
    """A server's object. Raises :class:`SeriesMismatch` when it can't be read."""

    def __init__(self, text: str) -> None:
        try:
            components = read_components(text)
        except ValueError as exc:
            raise SeriesMismatch("the server's copy can't be read") from exc
        #: The parsed ``VEVENT``s of the text, which changes to the lines leave as they were.
        self.components: list[IEvent] = components
        self._parts: list[Line | EventLines] = []
        self._ending: str = "\r\n" if "\r\n" in text else "\n"
        self._zones: set[str] = set()
        self.events: list[EventLines] = []
        self._read(text)
        if len(self.events) != len(components):
            raise SeriesMismatch("the server's copy can't be read")
        for event, component in zip(self.events, components, strict=True):
            event.component = component

    def copy(self) -> Document:
        """The same document, to be changed without changing this one. Nothing is parsed."""
        other = Document.__new__(Document)
        other.components = self.components
        other._ending = self._ending
        other._zones = set(self._zones)
        copies = {id(event): event.copy_without(()) for event in self.events}
        other.events = list(copies.values())
        other._parts = [
            part if isinstance(part, Line) else copies[id(part)] for part in self._parts
        ]
        return other

    @property
    def changed(self) -> bool:
        return any(event.changed or event.removed for event in self.events)

    def series(self, uid: str) -> tuple[EventLines, list[EventLines]]:
        """The event with this ``UID``, and the overrides of its occurrences."""
        same = [event for event in self.events if str(event.component.get("uid")) == uid]
        masters = [event for event in same if event.component.get("recurrence-id") is None]
        if same and not masters:
            raise SeriesMismatch("you are invited to only some dates of this series")
        if len(masters) != 1 or not masters[0].named("DTSTART"):
            raise SeriesMismatch("the server's copy has no such event")
        return masters[0], [event for event in same if event is not masters[0]]

    def only_date(self, uid: str) -> EventLines | None:
        """The one date the document holds of the series with this ``UID``, or ``None`` when it
        holds the series itself or several dates."""
        same = [event for event in self.events if str(event.component.get("uid")) == uid]
        alone = len(same) == 1 and same[0].component.get("recurrence-id") is not None
        return same[0] if alone and same[0].named("DTSTART") else None

    def add_event(self, event: EventLines) -> None:
        """Put one more event behind the last."""
        last = self.events[-1]
        at = next(n for n, part in enumerate(self._parts) if part is last)
        self._parts.insert(at + 1, event)
        self.events.append(event)

    def add_timezone(self, name: str, since: date) -> None:
        """Define a zone the events use, as RFC 5545 requires, unless it is defined already."""
        if name in self._zones:
            return
        text = Timezone.from_tzid(name, first_date=since.replace(year=since.year - 1, day=1))
        raw = text.to_ical().decode().replace("\r\n", self._ending)
        at = next(n for n, part in enumerate(self._parts) if _begins_component(part))
        self._parts.insert(at, Line(raw))
        self._zones.add(name)

    def render(self) -> str:
        return "".join(line.raw for line in self._rendered())

    def _rendered(self) -> Iterator[Line]:
        for part in self._parts:
            if isinstance(part, Line):
                yield part
            elif not part.removed:
                yield from part.lines

    def _read(self, text: str) -> None:
        open_components: list[str] = []
        event: EventLines | None = None
        for line in _content_lines(text):
            name, _, value = line.parts
            value = value.strip().upper()
            if name == "BEGIN":
                open_components.append(value)
                if value == "VEVENT":
                    event = EventLines(self._ending)
                    self.events.append(event)
                    self._parts.append(event)
            elif event is not None and name != "END" and open_components[-1] == "VEVENT":
                event.own.append(line)
            elif name == "TZID" and open_components[-1:] == ["VTIMEZONE"]:
                self._zones.add(line.parts[2])
            (self._parts if event is None else event.lines).append(line)
            if name == "END" and open_components:
                if open_components.pop() == "VEVENT":
                    event = None


def as_document(source: Document | str) -> Document:
    """For reading only. Raises :class:`SeriesMismatch` as `Document` does."""
    return source if isinstance(source, Document) else Document(source)


def editable(source: Document | str) -> Document:
    """A document to change, leaving ``source`` as it is. Raises as `as_document` does."""
    return source.copy() if isinstance(source, Document) else Document(source)


def _begins_component(part: Line | EventLines) -> bool:
    return isinstance(part, EventLines) or (
        part.parts[0] == "BEGIN" and part.parts[2].strip().upper() != "VCALENDAR"
    )


def _content_lines(text: str) -> Iterator[Line]:
    # Joined once per line: a document may fold one value into millions of pieces.
    pieces: list[str] = []
    for found in _PHYSICAL_LINE.finditer(text):
        raw = found.group()
        if pieces and raw[0] not in " \t":
            yield Line("".join(pieces))
            pieces = []
        pieces.append(raw)
    if pieces:
        yield Line("".join(pieces))


def _folded(text: str, ending: str) -> str:
    """The content line broken every 75 octets, never inside a character."""
    lines: list[str] = []
    current, size = "", 0
    for character in text:
        width = len(character.encode())
        if size + width > _FOLD_OCTETS:
            lines.append(current)
            current, size = " ", 1
        current += character
        size += width
    return ending.join([*lines, current]) + ending


def param_names(params: str) -> Sequence[str]:
    """The names in a line's parameters, in capitals."""
    found = re.finditer(r';([A-Za-z0-9-]+)=(?:"[^"]*"|[^";:])*', params)
    return [name[1].upper() for name in found]


def param_value(params: str, name: str) -> str | None:
    """The value of a line's parameter, without its quotes."""
    found = re.search(rf';{name}=(?:"([^"]*)"|([^";:]*))', params, re.IGNORECASE)
    return (found[1] or found[2]) if found else None


def without_param(params: str, name: str) -> str:
    """A line's parameters without the one named ``name``."""
    return re.sub(rf';{name}=(?:"[^"]*"|[^";:])*', "", params, flags=re.IGNORECASE)
