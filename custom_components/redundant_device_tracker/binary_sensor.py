"""Whether the thing moves now, and since when.

The positions of the eligible trackers decide. A moving rule of an item can say it sooner.
"""

from collections.abc import Mapping
from dataclasses import asdict, astuple, dataclass
from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.components.zone import ENTITY_ID_HOME, in_zone
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event, async_track_time_interval
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.util import dt as dt_util

from .const import ATTR_REASON, ATTR_SINCE, CONF_ITEMS, DOMAIN, SIGNAL_MOVEMENT, SIGNAL_RESYNC
from .motion import SURE, Fix, Motion, decide, fading
from .profile import profile_of
from .resolver import UNUSABLE_STATES, Item, condition_holds, item_from_mapping, known_match, moving_items

# Some trackers say when the position was measured. SmartThings Find uses this name.
ATTR_LOCATION_TIME = "location_time"
# A position that is less accurate than this says nothing about moving.
MAX_ACCURACY_METERS = 200


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the moving sensor of this entry."""
    async_add_entities([MovingSensor(entry)])


def _fix(state: State | None, max_accuracy: float) -> Fix | None:
    """The position of a tracker and when it was measured. None without a usable position."""
    if state is None or state.state in UNUSABLE_STATES or state.attributes.get("latitude") is None:
        return None
    if (state.attributes.get("gps_accuracy") or 0) > max_accuracy:
        return None
    measured = state.attributes.get(ATTR_LOCATION_TIME)
    if isinstance(measured, str):
        measured = dt_util.parse_datetime(measured)
    when = measured if isinstance(measured, datetime) and measured.tzinfo else state.last_updated
    # A clock that is ahead must not block the positions that follow.
    time = min(when, state.last_updated).timestamp()
    accuracy = state.attributes.get("gps_accuracy") or 0
    return Fix(time, state.attributes["latitude"], state.attributes["longitude"], accuracy)


@dataclass(frozen=True, slots=True)
class _StoredMovement(ExtraStoredData):
    """Which rules said that it moves, since when, and the positions. Kept across restarts and reloads."""

    rules: list[list[str | None]]
    since: float | None
    sign: float
    moving: bool | None
    motion: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        """Return the data to store."""
        return asdict(self)


class MovingSensor(BinarySensorEntity, RestoreEntity):
    """On while the thing moves."""

    _attr_device_class = BinarySensorDeviceClass.MOVING
    _attr_has_entity_name = True
    _attr_should_poll = False
    _attr_translation_key = "moving"

    def __init__(self, entry: ConfigEntry) -> None:
        """Read the items from the entry."""
        self._items = [item_from_mapping(item) for item in entry.options.get(CONF_ITEMS, [])]
        self._rules: frozenset[Item] = frozenset()
        self._profile = profile_of(entry.options)
        self._max_accuracy = min(MAX_ACCURACY_METERS, self._profile.same_place_meters)
        self._motion = Motion(self._profile)
        self._since: float | None = None
        # The last time a rule was really true, and not only kept by its condition.
        self._sign = 0.0
        # When the first of the current rules became true.
        self._rule_start: float | None = None
        self._confidence: int | None = None
        self._moving: bool | None = None
        self._rule_true = False
        # Whether an item with a condition has it true now.
        self._condition_true = False
        self._entry_id = entry.entry_id
        self._attr_unique_id = f"{entry.entry_id}_moving"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name=entry.title)

    def _value_of(self, entity_id: str, attribute: str | None) -> str | None:
        if (state := self.hass.states.get(entity_id)) is None:
            return None
        value = state.state if attribute is None else state.attributes.get(attribute)
        return None if value is None else str(value)

    def _at_home(self) -> bool:
        """Whether the last position is in the home zone. As in Home Assistant, its accuracy counts."""
        newest, home = self._motion.newest, self.hass.states.get(ENTITY_ID_HOME)
        return bool(newest and home and in_zone(home, newest.latitude, newest.longitude, newest.accuracy))

    def _counts(self, item: Item, fix: Fix) -> bool:
        """Whether a position says where the thing is. One from before the condition was true does not."""
        if item.entity is None or item.attribute or (state := self.hass.states.get(item.entity)) is None:
            return True
        return fix.time >= state.last_changed.timestamp()

    @callback
    def _update(self, now: float) -> None:
        """Take the new positions and rules, and correct since when."""
        fixes = [
            fix
            for item in self._items
            if condition_holds(item, self._value_of)
            and (fix := _fix(self.hass.states.get(item.tracker), self._max_accuracy))
            and self._counts(item, fix)
        ]
        for fix in sorted(fixes, key=lambda fix: fix.time):
            self._motion.add(fix)

        known = [
            known_match(self._value_of, item.entity, item.attribute, item.state) for item in self._items if item.entity
        ]
        if any(known):
            if not self._condition_true:
                self._motion.condition_changed(None)
            self._condition_true = True
        elif self._condition_true and None not in known:
            self._motion.condition_changed(now)
            self._condition_true = False

        before = self._rules
        self._rules = moving_items(self._items, self._value_of, before)
        rule_true = any(
            item.moving_entity and known_match(self._value_of, item.moving_entity, None, item.moving_state)
            for item in self._rules
        )
        if rule_true or self._rule_true:
            # Also when it stopped being true just now: it was true until this moment.
            self._sign = now
        self._rule_true = rule_true
        if self._rules and not before:
            self._rule_start = now
        if self._at_home():
            # At home it is never moving. A rule that is true counts again when it leaves.
            self._motion.arrive(after_trip=bool(before and self._moving))
            if not rule_true:
                self._rules = frozenset()
            self._moving, self._confidence, self._since = False, 0, self._motion.since
            return
        sign = min(now, max(self._sign, self._motion.last_sign))
        if before and not self._rules:
            # Nobody knew if it moved since the last sign. Now it is clear that it did not.
            self._motion.parked(sign, now)

        confidence = self._motion.confidence(now)
        if rule_true:
            confidence = SURE
        elif self._rules:
            by_positions = (confidence or 0) if self._motion.moving else 0
            confidence = max(fading(now - sign, self._profile.silence_seconds), by_positions)
        was_moving, self._moving = self._moving, decide(self._moving, confidence, self._profile)
        if self._moving is False and (self._rules or self._motion.moving):
            # Nothing says any more that it moves.
            if self._rules:
                self._rules = frozenset()
                self._motion.parked(sign, now, assumed=True)
            elif confidence is not None and confidence <= self._profile.stopped_below:
                self._motion.settle()
            confidence = self._motion.confidence(now)
        self._confidence = confidence
        self._correct_since(now, was_moving=was_moving)

    def _correct_since(self, now: float, *, was_moving: bool | None) -> None:
        """The start of the current state: where the gray area before it began."""
        if not self._moving:
            # While positions hint that it moves, but not enough, it is still stopped since the same time.
            if not self._motion.moving:
                self._since = self._motion.since
            return
        starts: list[float | None] = []
        if was_moving:
            starts.append(self._since)
        elif self._rules:
            # The rule can have started at home, before it left.
            starts.append(min(now, max(self._rule_start or now, self._motion.seen)))
        # The positions can show that it left before the rule noticed.
        starts.append(self._motion.since if self._motion.moving else None if was_moving else self._motion.left(now))
        self._since = min((start for start in starts if start is not None), default=now)

    @callback
    def _refresh(self, now: float) -> None:
        """Update, and write when something changed."""
        old, confidence = (self.is_on, self.extra_state_attributes), self._confidence
        self._update(now)
        changed = (self.is_on, self.extra_state_attributes) != old
        if changed:
            self.async_write_ha_state()
        if changed or self._confidence != confidence:
            self._announce()

    @callback
    def _announce(self) -> None:
        """Tell the sensors if it moves, since when, and how sure that is."""
        async_dispatcher_send(
            self.hass, SIGNAL_MOVEMENT.format(self._entry_id), self.is_on, self._since_time, self._confidence
        )

    async def async_added_to_hass(self) -> None:
        """Restore the last state, then follow the trackers and the entities of the rules."""
        await super().async_added_to_hass()
        if (stored := await self.async_get_last_extra_data()) is not None:
            data = stored.as_dict()
            self._rules = frozenset(item for item in self._items if list(astuple(item)) in data["rules"])
            self._since = data["since"]
            self._sign = data["sign"]
            self._moving = data["moving"]
            self._motion = Motion.from_dict(data["motion"], self._profile)
            if data["rules"] and not self._rules:
                # The item that said it moves is gone.
                now = dt_util.utcnow().timestamp()
                self._motion.parked(now, now)
        self._update(dt_util.utcnow().timestamp())

        @callback
        def _changed(event: Event[EventStateChangedData]) -> None:
            self._refresh(event.time_fired.timestamp())

        @callback
        def _tick(now: datetime) -> None:
            self._refresh(now.timestamp())

        watched = {
            entity for item in self._items for entity in (item.tracker, item.entity, item.moving_entity) if entity
        }
        self.async_on_remove(async_track_state_change_event(self.hass, watched, _changed))
        self.async_on_remove(async_track_time_interval(self.hass, _tick, timedelta(minutes=1)))
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_RESYNC.format(self._entry_id), self._announce))

    @property
    def _since_time(self) -> datetime | None:
        return None if self._since is None else dt_util.utc_from_timestamp(self._since)

    @property
    def is_on(self) -> bool | None:
        """True while the thing moves. None before anything is known."""
        return self._moving

    @property
    def extra_state_attributes(self) -> Mapping[str, Any]:
        """Show since when, which can be corrected backwards, and what says that it moves."""
        reason = None
        if self._moving:
            reason = "rule" if self._rules else "position"
        return {ATTR_SINCE: self._since_time, ATTR_REASON: reason}

    @property
    def extra_restore_state_data(self) -> ExtraStoredData:
        """Keep the state across a restart."""
        return _StoredMovement(
            [list(astuple(item)) for item in self._rules],
            self._since,
            self._sign,
            self._moving,
            self._motion.as_dict(),
        )
