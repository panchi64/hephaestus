"""How many requests one model server should serve at once, learned from the ones it served.

Each finished request is compared with what it would have taken alone. Its **relative
speed** is the expected solo time over the actual time, and the **gain** of a level is the
number of requests in flight times that speed: a server that takes requests one at a time
gains 1.0 at every level, one that serves two without slowing either gains 2.0.

A personal server starts at one and earns each level in a trial. A hosted one starts with
no limit and is cut when it says it is overloaded.

Nothing here knows about runs, tools or people. The only evidence is a request the server
finished, or one it was given and failed, so time in which nothing was asked of a server
says nothing about it.
"""

from __future__ import annotations

import logging
import statistics
from collections import defaultdict, deque
from collections.abc import Callable
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)

#: Finished requests at a new level before it is judged.
TRIAL_REQUESTS = 8
#: How long a trial may go undecided, counting only time with that many requests open.
TRIAL_LIMIT_S = 600.0
#: How long after a failed level or a cut before trying to grow. It doubles with each
#: failure in a row: every trial is another chance for luck to pass a level that gains nothing.
GROWTH_WAIT_S = 600.0
GROWTH_WAIT_MAX_S = 7200.0
#: A new level must gain at least this much over the last, and more on a noisy server.
MIN_GAIN = 0.10
#: Requests at a kept level before it is reviewed, and the gain it must still show.
REVIEW_REQUESTS = 16
REVIEW_GAIN = 0.05
#: Below this fraction of its solo speed a request is too slow to be worth the company.
MIN_SPEED = 0.5
#: A level this close to a perfect gain doubles the next step.
NEAR_PERFECT = 0.8
#: Solo requests needed before anything can be compared with them.
SOLO_REQUESTS = 4
#: Back off when the median gain of this many shared requests falls under the floor: the
#: server does less in company than it does alone.
LOSS_REQUESTS = 4
LOSS_FLOOR = 0.9
#: Overload signals this close together are one event.
CUT_COOLDOWN_S = 15.0
#: Successes that earn a cut hosted server one more place.
REGAIN_REQUESTS = 5

#: Fewer tokens than this say more about fixed overhead than about speed.
_MIN_READ_TOKENS = 256
_MIN_WRITTEN_TOKENS = 16
_KEPT = 8
_GAINS_KEPT = 24


@dataclass(frozen=True)
class Served:
    """One request a server finished."""

    model: str
    #: The whole prompt.
    context_tokens: int
    #: Prompt tokens it would have had to read had it been alone.
    new_tokens: int
    #: Prompt tokens it did read.
    read_tokens: int
    written_tokens: int
    total_s: float
    #: Until its first output; None when the response came in one piece.
    first_s: float | None
    #: Requests in flight on the server, itself included, averaged over its life.
    company: float
    #: The most there were at once.
    peak: int


@dataclass
class _Solo:
    """One model's speeds with the server to itself."""

    reading: deque[float] = field(default_factory=lambda: deque[float](maxlen=_KEPT))
    overhead: deque[float] = field(default_factory=lambda: deque[float](maxlen=_KEPT))
    #: Tokens a second by the prompt's size, in doublings: writing slows as it grows.
    writing: dict[int, deque[float]] = field(
        default_factory=lambda: defaultdict[int, deque[float]](lambda: deque(maxlen=_KEPT))
    )
    requests: int = 0

    def learn(self, request: Served) -> None:
        if not request.first_s:
            return
        self.requests += 1
        if request.read_tokens >= _MIN_READ_TOKENS:
            overhead = min(self.start_s(), request.first_s / 2)
            self.reading.append(request.read_tokens / (request.first_s - overhead))
        else:
            self.overhead.append(request.first_s)
        writing_s = request.total_s - request.first_s
        if request.written_tokens < _MIN_WRITTEN_TOKENS or writing_s <= 0:
            return
        speed = request.written_tokens / writing_s
        known = self.writing_speed(request.context_tokens)
        # A server that holds a tool call back until it is whole seems to write it at once.
        if known is None or speed < 2 * known:
            self.writing[request.context_tokens.bit_length()].append(speed)

    def start_s(self) -> float:
        return statistics.median(self.overhead) if self.overhead else 0.0

    def reading_s(self, tokens: int) -> float:
        """How long the first output takes after ``tokens`` of new prompt."""
        speed = statistics.median(self.reading) if self.reading else None
        return self.start_s() + (tokens / speed if speed else 0.0)

    def writing_speed(self, context_tokens: int) -> float | None:
        size = context_tokens.bit_length()
        nearest = min(
            (each for each, speeds in self.writing.items() if speeds),
            key=lambda each: abs(each - size),
            default=None,
        )
        return None if nearest is None else statistics.median(self.writing[nearest])


@dataclass
class _Trial:
    level: int
    #: The level to go back to.
    before: int
    open_s: float = 0.0
    gains: list[float] = field(default_factory=list)
    speeds: list[float] = field(default_factory=list)
    companies: list[float] = field(default_factory=list)


@dataclass(frozen=True)
class Standing:
    """Everything a learner's next decision rests on, for reading and comparing."""

    level: int | None
    #: The gains of a trial under way, and how long it has been open; None without one.
    trial: tuple[tuple[float, ...], float] | None
    #: Median gain by the number of requests in flight.
    gains: dict[int, float]
    #: Median solo reading speed by model, in tokens a second.
    reading: dict[str, float]


class Learner:
    """One server's level. ``clock`` is monotonic seconds."""

    def __init__(self, name: str, *, personal: bool, clock: Callable[[], float]) -> None:
        self._name: str = name
        self._personal: bool = personal
        self._clock: Callable[[], float] = clock
        self._level: int | None = 1 if personal else None
        self._solo: dict[str, _Solo] = {}
        # The gain of each request, under the number of requests it ran among.
        self._gains: dict[int, deque[float]] = defaultdict(lambda: deque(maxlen=_GAINS_KEPT))
        self._shared: deque[float] = deque(maxlen=LOSS_REQUESTS)
        self._failures: int = 0
        self._trial: _Trial | None = None
        self._step: int = 1
        self._grow_after: float = 0.0
        self._cut_until: float = 0.0
        # A cut hosted server's level when it was cut, and its successes since the last step.
        self._ceiling: int | None = None
        self._successes: int = 0

    @property
    def level(self) -> int | None:
        """Requests the server should have at once; None is no limit."""
        return self._level

    @property
    def trying(self) -> bool:
        return self._trial is not None

    def standing(self) -> Standing:
        trial = self._trial
        return Standing(
            level=self._level,
            trial=None if trial is None else (tuple(trial.gains), trial.open_s),
            gains={n: statistics.median(gains) for n, gains in self._gains.items() if gains},
            reading={
                model: statistics.median(solo.reading)
                for model, solo in self._solo.items()
                if solo.reading
            },
        )

    def reading_s(self, model: str, tokens: int) -> float | None:
        """How long ``model`` takes to read ``tokens`` alone; None until it has been seen."""
        solo = self._solo.get(model)
        return solo.reading_s(tokens) if solo and solo.requests >= SOLO_REQUESTS else None

    def alone_s(self, model: str, *, context: int, new: int, written: int) -> float | None:
        """How long ``model`` would have taken alone to get as far as ``written`` tokens."""
        solo = self._solo.get(model)
        if solo is None or solo.requests < SOLO_REQUESTS:
            return None
        speed = solo.writing_speed(context)
        return None if speed is None else solo.reading_s(new) + written / speed

    def fail_trial(self, why: str) -> None:
        """End a trial that has shown enough before its requests finish."""
        if self._trial is not None:
            self._end_trial(self._trial, kept=None, why=why)

    # --- evidence -------------------------------------------------------------
    def served(self, request: Served) -> None:
        """Learn from a finished request."""
        solo = self._solo.setdefault(request.model, _Solo())
        alone = request.company < 1.1
        expected = self.alone_s(
            request.model,
            context=request.context_tokens,
            new=request.new_tokens,
            written=request.written_tokens,
        )
        if alone:
            solo.learn(request)
        # One left over from a crowd the level no longer allows tells of that crowd.
        crowded = self._level is not None and request.peak > self._level
        if expected is not None and request.total_s > 0 and not crowded:
            self._score(request.company, expected / request.total_s)
        if not self._personal:
            self._regain()

    def overloaded(self, reason: str, in_flight: int) -> None:
        """The server failed or stalled with ``in_flight`` requests on it. One request alone
        can't be made lighter by a lower level."""
        now = self._clock()
        if in_flight < 2 or now < self._cut_until:
            return
        self._cut_until = now + CUT_COOLDOWN_S
        self._hold_growth()
        level = max(1, in_flight // 2)
        if self._trial is not None:
            # What the trial went wrong at was the new level, not the one before it.
            level = self._trial.before
            self._trial = None
        elif not self._personal:
            probed = self._ceiling is not None and in_flight == self._ceiling + 1
            self._ceiling = in_flight - 1
            level = self._ceiling if probed else level
        if self._level is not None:
            level = min(level, self._level)
        self._successes = 0
        self._shared.clear()
        self._move(level, f"{reason} with {in_flight} in flight")

    # --- growing --------------------------------------------------------------
    def try_more(self, model: str, wanted: int, bound: int | None) -> None:
        """Start a trial if ``wanted`` requests for ``model`` would use one. ``bound`` is the
        most the server says it serves."""
        level = self._level
        if level is None or not self._personal or self._trial is not None:
            return
        solo = self._solo.get(model)
        target = min(level + self._step, wanted, bound if bound is not None else wanted)
        if target <= level or self._clock() < self._grow_after:
            return
        if solo is None or solo.requests < SOLO_REQUESTS:
            return
        if len(self._gains[level]) < TRIAL_REQUESTS:
            return
        self._trial = _Trial(level=target, before=level)
        self._move(target, "a trial")

    def tick(self, seconds: float, in_flight: int) -> None:
        """Count ``seconds`` with ``in_flight`` requests open towards a trial's limit."""
        trial = self._trial
        if trial is None or in_flight <= trial.before:
            return
        trial.open_s += seconds
        if trial.open_s >= TRIAL_LIMIT_S:
            self._end_trial(trial, kept=None, why="the trial settled nothing")

    # --- internals ------------------------------------------------------------
    def _score(self, company: float, speed: float) -> None:
        gain = company * speed
        trial = self._trial
        if trial is not None and company >= trial.before + 0.6:
            trial.gains.append(gain)
            trial.speeds.append(speed)
            trial.companies.append(company)
            if len(trial.gains) >= TRIAL_REQUESTS:
                self._judge(trial)
            return
        self._gains[max(1, round(company))].append(gain)
        if company < 1.6 or not self._personal:
            return
        self._shared.append(gain)
        if len(self._shared) == LOSS_REQUESTS and statistics.median(self._shared) < LOSS_FLOOR:
            self.overloaded("less done together than alone", max(2, round(company)))
        elif trial is None:
            self._review()

    def _review(self) -> None:
        """Step back below the first number of requests that no longer earns its place. Every
        number up to the level is looked at, since demand may never fill the level itself."""
        for company in range(2, (self._level or 1) + 1):
            if len(self._gains[company]) < REVIEW_REQUESTS:
                continue
            gain = statistics.median(self._gains[company])
            # Far enough below for the difference to show through the noise.
            lower = max(1, round(company * 2 / 3))
            below = self._gains[lower]
            usual = statistics.median(below) if len(below) >= TRIAL_REQUESTS else 0.0
            if gain < usual * (1 + REVIEW_GAIN) or gain < MIN_SPEED * company:
                self._gains[company].clear()
                self._hold_growth()
                self._move(lower, f"gain {gain:.2f} against {usual:.2f} at {lower}")
                return
            if company == self._level:
                self._failures = 0

    def _hold_growth(self) -> None:
        wait = GROWTH_WAIT_S * (1 << min(self._failures, 10))
        self._failures += 1
        self._step = 1
        self._grow_after = self._clock() + min(wait, GROWTH_WAIT_MAX_S)

    def _judge(self, trial: _Trial) -> None:
        gain, speed = statistics.median(trial.gains), statistics.median(trial.speeds)
        previous = self._gains[trial.before]
        usual = statistics.median(previous)
        reached = max(trial.before + 1, min(trial.level, round(statistics.median(trial.companies))))
        # A small step up can only gain so much, however good the server.
        possible = reached / trial.before - 1
        margin = min(max(MIN_GAIN, _spread(previous)), possible / 2)
        why = f"gain {gain:.2f} against {usual:.2f}, each at {speed:.0%} of its solo speed"
        if gain < usual * (1 + margin) or speed < MIN_SPEED:
            self._end_trial(trial, kept=None, why=why)
            return
        # The trial's own samples are not kept: having passed, they lean towards luck.
        self._gains[reached].clear()
        near = gain >= NEAR_PERFECT * statistics.median(trial.companies)
        self._step = reached if near else 1
        self._end_trial(trial, kept=reached, why=why)

    def _end_trial(self, trial: _Trial, *, kept: int | None, why: str) -> None:
        self._trial = None
        if kept is None:
            self._hold_growth()
        if kept == self._level:
            logger.info("model server %s: keeps level %s (%s)", self._name, kept, why)
        self._move(trial.before if kept is None else kept, why)

    def _regain(self) -> None:
        if self._level is None or self._ceiling is None:
            return
        self._successes += 1
        if self._successes < REGAIN_REQUESTS:
            return
        self._successes = 0
        if self._level < self._ceiling:
            self._move(self._level + 1, "it has kept up")
        elif self._clock() >= self._grow_after:
            # Past the level it was cut at, twice over: whatever cut it has gone.
            if self._level >= 2 * (self._ceiling + 1):
                self._ceiling = None
                self._failures = 0
                self._move(None, "it has kept up")
            else:
                self._move(self._level + 1, "it has kept up")

    def _move(self, level: int | None, why: str) -> None:
        if level != self._level:
            logger.info("model server %s: level %s -> %s (%s)", self._name, self._level, level, why)
            self._level = level


def _spread(values: deque[float]) -> float:
    """Half the middle spread of ``values``, relative to their median."""
    if len(values) < 4:
        return 0.0
    low, middle, high = statistics.quantiles(values, n=4)
    return (high - low) / 2 / middle if middle else 0.0
