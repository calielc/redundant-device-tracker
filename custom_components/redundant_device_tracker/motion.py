"""Tell from positions alone whether a thing moved, and since when. Pure logic, no Home Assistant objects.

Bluetooth tags report late, scatter around the real place, and now and then report a place that is far away. So one far
position is never believed. The next position decides: back at the old place means that the far one was wrong, and
another far one means that the thing left. The times are then corrected backwards, to when it really happened.
"""

import math
from collections.abc import Mapping
from dataclasses import astuple, dataclass, replace
from statistics import median
from typing import Any


@dataclass(frozen=True, slots=True)
class Profile:
    """How a type of thing moves."""

    # Positions within this range are the same place. Trackers scatter, and a boat swings around its anchor.
    same_place_meters: float
    # Two positions at one place count as parked only when they are this far apart in time.
    stop_seconds: float
    # Without a sign of moving for this long, the confidence is down to 40.
    silence_seconds: float
    # A usual speed, to estimate when it left.
    kilometers_per_hour: float
    icon: str | None = None
    # The edges of the gray area, in percent of confidence.
    stopped_below: float = 40
    moving_above: float = 60


OTHER = "other"
# The car is measured: its tag scattered up to 190 m around the real place. The other types are estimates.
PROFILES = {
    "car": Profile(200, 120, 900, 30, "mdi:car"),
    "motorcycle": Profile(200, 120, 900, 30, "mdi:motorbike"),
    "bicycle": Profile(150, 180, 900, 15, "mdi:bicycle"),
    # A boat drifts, and is slow: it takes more to believe that it left, and longer to believe that it stopped.
    "boat": Profile(300, 600, 1800, 10, "mdi:sail-boat", stopped_below=30, moving_above=70),
    # A phone reports often, so silence soon means that the person stopped.
    "person": Profile(100, 300, 900, 5, "mdi:account", stopped_below=50),
    # A pet wanders around its home.
    "pet": Profile(150, 300, 900, 4, "mdi:paw", moving_above=70),
    # A bag has a tag like the car, and is carried or driven. With only a tag, the gaps between positions are long.
    "bag": Profile(250, 300, 900, 15, "mdi:bag-personal", stopped_below=30),
    OTHER: Profile(200, 120, 900, 30),
}
# Two far positions are different places from this part of the range. A thing that drives slowly is still driving.
FAR_STEP = 0.5
# After the condition of a tracker ended, such as a phone that left the car, the silence counts this much sooner.
ENDED_FACTOR = 5
# How sure it is that it moves, in percent. These are levels for the evidence, not measured chances.
SURE = 100
# While it moves, each far position makes it more sure: 70 after the second one, then 80, then 90.
MOST_BY_POSITIONS = 90
FIRST_BY_POSITIONS = 50
MORE_BY_POSITION = 10
# Without a new sign it falls from here, and gets to the second number after the silence of the profile.
NO_SIGN = 60
SILENT = 40
ONE_FAR_POSITION = 50
STOPPED_BY_SILENCE = 20
JUST_STOPPED = 10
# With this many positions at one place, it is sure that it stopped.
SURE_POSITIONS = 3
# The place is the median of the last positions there.
PLACE_SIZE = 7


@dataclass(frozen=True, slots=True)
class Fix:
    """A position and when it was measured, in seconds."""

    time: float
    latitude: float
    longitude: float
    accuracy: float = 0


def meters(a: Fix, b: Fix) -> float:
    """Distance between two positions. A flat map is good enough to compare places."""
    north = (a.latitude - b.latitude) * 111_200
    east = (a.longitude - b.longitude) * 111_320 * math.cos(math.radians((a.latitude + b.latitude) / 2))
    return math.hypot(north, east)


def fading(age: float, silence_seconds: float) -> int:
    """How sure it is that it still moves, this long after the last sign of moving."""
    return max(0, round(NO_SIGN - (NO_SIGN - SILENT) * max(0.0, age) / silence_seconds))


def decide(moving: bool | None, confidence: int | None, profile: Profile) -> bool | None:
    """Whether it moves. In the gray area between the two edges, it stays what it was."""
    if confidence is None:
        return None
    if confidence > profile.moving_above or confidence == SURE:
        return True
    if confidence <= profile.stopped_below:
        return False
    return bool(moving)


class Motion:
    """Moving or parked, and since when."""

    def __init__(self, profile: Profile = PROFILES[OTHER]) -> None:
        """Nothing is known before the first position."""
        self._profile = profile
        self.moving = False
        self.since: float | None = None
        self._place: list[Fix] = []  # parked: the last positions there. Moving: the positions where it is now.
        self._far: Fix | None = None  # parked: one far position that is not believed yet
        self._newest: Fix | None = None
        self._assumed = False  # parked only because there was no sign of moving for long
        self._ended: float | None = None  # when the last condition ended during this trip
        self._drove_on = False  # one position after that was at another place
        self._steps = 0  # how many far positions in a row showed that it moves
        self._seen = 0.0  # when it was last seen at the place

    @property
    def place(self) -> Fix | None:
        """Where it is: the middle of the last positions there."""
        if not self._place:
            return None
        return Fix(
            self._place[-1].time, median(f.latitude for f in self._place), median(f.longitude for f in self._place)
        )

    def _park(self, fixes: list[Fix]) -> None:
        """Parked since the first of these positions."""
        self.moving = False
        self.since = fixes[0].time
        self._place = fixes[-PLACE_SIZE:]
        self._seen = fixes[-1].time
        self._far = None
        self._assumed = False
        self._ended = None

    @property
    def last_sign(self) -> float:
        """The last sign of moving: when it was first seen at the place where it is now."""
        if self.moving:
            return self._place[0].time
        return self._far.time if self._far else self.since or 0.0

    def left(self, now: float) -> float | None:
        """When it left, estimated from one far position. None without one, or when it is old."""
        if self._far is None or (place := self.place) is None:
            return None
        if now - self._far.time > self._profile.silence_seconds:
            return None
        travel = meters(self._far, place) / (self._profile.kilometers_per_hour / 3.6)
        return max(self._seen, self._far.time - travel)

    def confidence(self, now: float) -> int | None:
        """How sure it is that it moves: 100 is surely moving, 0 is surely stopped. None when nothing is known."""
        if self.since is None:
            return None
        if self.moving:
            age = now - self.last_sign
            silence = self._profile.silence_seconds / (ENDED_FACTOR if self._ended else 1)
            if age <= silence / 3:
                # Positions come minutes apart. This one still counts.
                return min(MOST_BY_POSITIONS, FIRST_BY_POSITIONS + MORE_BY_POSITION * self._steps)
            return fading(age, silence)
        if self._far:
            # Without a second one, it is worth less and less.
            age = now - self._far.time
            fresh = age <= self._profile.silence_seconds / 3
            return ONE_FAR_POSITION if fresh else min(ONE_FAR_POSITION, fading(age, self._profile.silence_seconds))
        if self._assumed:
            return STOPPED_BY_SILENCE
        return 0 if len(self._place) >= SURE_POSITIONS else JUST_STOPPED

    def parked(self, since: float, now: float, *, assumed: bool = False) -> None:
        """Another signal says that it is parked, at the newest position. Positions from before now are ignored."""
        if self._newest:
            self._newest = replace(self._newest, time=now)
            self._park([self._newest])
        self.moving = False
        self.since = since
        self._assumed = assumed

    def add(self, fix: Fix) -> None:
        """Take a new position. One that is older than the newest one is ignored.

        So is one with the very same coordinates: a tag repeats its last position with a new time while it drives.
        """
        if self._newest and (
            fix.time <= self._newest.time
            or (fix.latitude, fix.longitude) == (self._newest.latitude, self._newest.longitude)
        ):
            return
        self._newest = fix
        place = self.place
        if place is None:
            self._place = [fix]
            self._seen = fix.time
            if self.since is None:
                self.since = fix.time
        elif self.moving:
            self._add_moving(fix)
        elif meters(fix, place) <= self._profile.same_place_meters:
            self._place = [*self._place, fix][-PLACE_SIZE:]
            self._seen = fix.time
            self._far = None
            self._assumed = False
        elif self._far is None:
            self._far = fix
        elif meters(fix, self._far) > self._profile.same_place_meters * FAR_STEP:
            # Two far places in a row: it is on its way.
            since = self.left(fix.time)
            if since is None:
                # The first one is old, so it says nothing about when this trip began.
                self._far = fix
                since = self.left(fix.time)
            self.since = since
            self.moving = True
            self._steps = 2
            self._place = [fix]
            self._far = None
        elif fix.time - self._far.time >= self._profile.stop_seconds:
            # Twice at the same new place: it already parked there.
            self._park([self._far, fix])

    def _add_moving(self, fix: Fix) -> None:
        if meters(fix, self._place[0]) > self._profile.same_place_meters:
            self._place = [fix]
            self._steps += 1
            if self._ended and fix.time > self._ended:
                # The first one can be where it parked. After the second one, it drives on without the one that left.
                self._ended = None if self._drove_on else self._ended
                self._drove_on = True
            return
        self._place.append(fix)
        if fix.time - self._place[0].time >= self._profile.stop_seconds:
            self._park(self._place)

    @property
    def newest(self) -> Fix | None:
        """The last position."""
        return self._newest

    @property
    def seen(self) -> float:
        """When it was last seen at the place where it stopped."""
        return self._seen

    def arrive(self, *, after_trip: bool) -> None:
        """The newest position is at a place where it cannot be moving, so one position is enough to stop there.

        After a trip that another signal confirmed, it stopped now, also when the positions hardly saw the trip.
        """
        if self.moving:
            self._park(self._place)
        elif self._far:
            self._park([self._far])
        elif after_trip and self._newest:
            self._park([self._newest])

    def condition_changed(self, ended: float | None) -> None:
        """A condition ended at this time, or None: one holds again. The end is a hint that the trip ended."""
        self._ended = ended if self.moving else None
        self._drove_on = False

    def settle(self) -> None:
        """There was no sign of moving for long: it is parked where it was last seen."""
        self._park(self._place)
        self._assumed = True

    def as_dict(self) -> dict[str, Any]:
        """The data to store."""
        return {
            "moving": self.moving,
            "since": self.since,
            "place": [list(astuple(fix)) for fix in self._place],
            "far": list(astuple(self._far)) if self._far else None,
            "newest": list(astuple(self._newest)) if self._newest else None,
            "seen": self._seen,
            "assumed": self._assumed,
            "steps": self._steps,
            "ended": self._ended,
            "drove_on": self._drove_on,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], profile: Profile = PROFILES[OTHER]) -> Motion:
        """Load stored data."""
        motion = cls(profile)
        motion.moving = data["moving"]
        motion.since = data["since"]
        motion._place = [Fix(*fix) for fix in data["place"]]
        motion._far = Fix(*data["far"]) if data["far"] else None
        motion._newest = Fix(*data["newest"]) if data["newest"] else None
        motion._seen = data["seen"]
        motion._assumed = data["assumed"]
        motion._steps = data["steps"]
        motion._ended = data.get("ended")
        motion._drove_on = data.get("drove_on", False)
        return motion
