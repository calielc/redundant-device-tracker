"""The redundant device tracker."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.components.zone import DOMAIN as ZONE_DOMAIN
from homeassistant.components.zone import ENTITY_ID_HOME
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_ENTITY_PICTURE, STATE_HOME, STATE_NOT_HOME
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.restore_state import ExtraStoredData, RestoreEntity
from homeassistant.util import dt as dt_util

from .const import (
    ATTR_ACTIVE_SOURCE,
    ATTR_REASON,
    ATTR_SOURCES,
    CONF_ITEMS,
    CONF_PICTURE,
    CONF_TYPE,
    DOMAIN,
    SIGNAL_RESYNC,
    SIGNAL_UPDATED,
)
from .motion import OTHER, PROFILES, Fix, meters
from .resolver import UNUSABLE_STATES, Item, Resolution, condition_holds, item_from_mapping, resolve


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the redundant tracker of this entry."""
    async_add_entities([RedundantTracker(entry)])


def _fix(state: State | None) -> list[Any] | None:
    """What a tracker reports: its state and position, or its zones without one. None when it has no data."""
    if state is None or state.state in UNUSABLE_STATES:
        return None
    attributes = state.attributes
    if attributes.get("latitude") is None:
        return [state.state, sorted(attributes.get("in_zones") or [])]
    return [state.state, attributes["latitude"], attributes.get("longitude"), attributes.get("gps_accuracy")]


def _adds_nothing(new: list[Any], known: list[Any] | None) -> bool:
    """Whether a position is less accurate than the known one, and its range includes the known one."""
    if known is None or len(new) != 4 or len(known) != 4 or (new[3] or 0) <= (known[3] or 0):
        return False
    return meters(Fix(0, new[1], new[2]), Fix(0, known[1], known[2])) <= new[3]


@dataclass(frozen=True, slots=True)
class _Followed:
    """The last report that the redundant tracker showed."""

    tracker: str
    fix: list[Any]
    seen: float


@dataclass(frozen=True, slots=True)
class _StoredReports(ExtraStoredData):
    """The last report of each tracker, kept across restarts and reloads."""

    fixes: dict[str, list[Any]]
    seen: dict[str, float]
    followed: _Followed | None

    def as_dict(self) -> dict[str, Any]:
        """Return the data to store."""
        followed = self.followed and [self.followed.tracker, self.followed.fix, self.followed.seen]
        return {"fixes": self.fixes, "seen": self.seen, "followed": followed}


class RedundantTracker(TrackerEntity, RestoreEntity):
    """A device tracker that follows the tracker of its group that reported last, among the eligible ones."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_entity_picture: str | None = None
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry) -> None:
        """Read the items from the entry."""
        self._items: list[Item] = [item_from_mapping(item) for item in entry.options.get(CONF_ITEMS, [])]
        self._own_picture: str | None = entry.options.get(CONF_PICTURE)
        self._attr_entity_picture = self._own_picture
        self._attr_icon = PROFILES[entry.options.get(CONF_TYPE, OTHER)].icon
        self._trackers = {item.tracker for item in self._items}
        self._fixes: dict[str, list[Any]] = {}
        self._seen: dict[str, float] = {}
        self._followed: _Followed | None = None
        self._resolution = Resolution(None, "not started")
        self._entry_id = entry.entry_id
        self._attr_unique_id = entry.entry_id
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name=entry.title)

    @property
    def _watched(self) -> list[str]:
        """Every entity whose change can change the result."""
        entities = [item.tracker for item in self._items] + [item.entity for item in self._items if item.entity]
        return list(dict.fromkeys(entities))

    def _value_of(self, entity_id: str, attribute: str | None) -> str | None:
        state = self.hass.states.get(entity_id)
        if state is None:
            return None
        if attribute is None:
            return state.state
        value = state.attributes.get(attribute)
        return None if value is None else str(value)

    def _resolve(self) -> Resolution:
        """Choose the tracker to follow.

        When the condition of the followed tracker ends, its last position stays until an eligible tracker
        reports a newer one. So a parked car does not jump back to an older position.
        """
        found = resolve(self._items, self._value_of, self._seen)
        last = self._followed
        if last is None or len(last.fix) != 4 or (found.source and self._seen.get(found.source, 0.0) > last.seen):
            return found
        numbers = [number for number, item in enumerate(self._items, start=1) if item.tracker == last.tracker]
        if any(condition_holds(self._items[number - 1], self._value_of) for number in numbers):
            return found
        return Resolution(last.tracker, f"item {numbers[0]}: last position before its condition ended", held=True)

    @callback
    def _follow(self) -> Resolution:
        """Choose the tracker to follow, and remember its report."""
        resolution = self._resolve()
        source = resolution.source
        if source and not resolution.held and source in self._fixes:
            self._followed = _Followed(source, self._fixes[source], self._seen[source])
        return resolution

    @callback
    def _update_picture(self) -> bool:
        """Take the picture of the first tracker in the list that has one. True when it changed.

        It does not depend on the followed tracker, so the picture on the map stays the same.
        A picture that was set in the options always wins.
        """
        if self._own_picture:
            return False
        for item in self._items:
            state = self.hass.states.get(item.tracker)
            if state and (picture := state.attributes.get(ATTR_ENTITY_PICTURE)):
                changed = picture != self._attr_entity_picture
                self._attr_entity_picture = picture
                return changed
        return False

    def _source_attributes(self) -> Mapping[str, Any]:
        if self._resolution.source and (state := self.hass.states.get(self._resolution.source)):
            return state.attributes
        return {}

    @callback
    def _announce(self) -> None:
        """Tell the sensors which tracker produced the current position, and when it reported."""
        source = self._resolution.source
        reported = dt_util.utc_from_timestamp(self._followed.seen) if source and self._followed else None
        async_dispatcher_send(self.hass, SIGNAL_UPDATED.format(self._entry_id), source, reported)

    @callback
    def _note_report(self, state: State | None, when: float) -> bool:
        """Remember what a tracker reports. False when it has no data, repeats its last report, or adds nothing.

        A tracker that was unavailable and comes back with the same position repeats itself.
        """
        fix = _fix(state)
        if state is None or fix is None or self._fixes.get(state.entity_id) == fix:
            return False
        resolution = self._resolve()
        source, known, seen = resolution.source, None, 0.0
        if resolution.held and self._followed:
            known, seen = self._followed.fix, self._followed.seen
        elif source in self._seen:
            known, seen = self._fixes.get(source), self._seen[source]
        if _adds_nothing(fix, known):
            if state.entity_id != source or resolution.held:
                # Keep it for when the followed tracker is no longer eligible, but do not follow it now.
                self._fixes[state.entity_id] = fix
                self._seen[state.entity_id] = min(when, seen - 0.001)
            return False
        self._fixes[state.entity_id] = fix
        self._seen[state.entity_id] = when
        return True

    @property
    def extra_restore_state_data(self) -> ExtraStoredData:
        """Keep the last reports, so that a restart does not make an old position look new."""
        return _StoredReports(dict(self._fixes), dict(self._seen), self._followed)

    async def _restore_reports(self) -> None:
        """Load the last reports of the trackers that are still in the group."""
        if (stored := await self.async_get_last_extra_data()) is None:
            return
        data = stored.as_dict()
        fixes, seen = data.get("fixes", {}), data.get("seen", {})
        for tracker in self._trackers & fixes.keys() & seen.keys():
            self._fixes[tracker] = fixes[tracker]
            self._seen[tracker] = seen[tracker]
        if (followed := data.get("followed")) and followed[0] in self._trackers:
            self._followed = _Followed(*followed)

    async def async_added_to_hass(self) -> None:
        """Follow the group."""
        await super().async_added_to_hass()

        @callback
        def _changed(event: Event[EventStateChangedData]) -> None:
            """Write when the choice changed, or when the followed tracker reported a new state or position.

            Updates of a tracker that is not followed, or of a condition that changed nothing, are ignored.
            Device trackers write every update, so writing on those would fake a new position.
            """
            entity_id = event.data["entity_id"]
            reported = entity_id in self._trackers and self._note_report(
                event.data["new_state"], event.time_fired.timestamp()
            )
            resolution = self._follow()
            choice_changed = resolution != self._resolution
            self._resolution = resolution
            picture_changed = self._update_picture()
            if choice_changed or (reported and entity_id == resolution.source and not resolution.held):
                self.async_write_ha_state()
                self._announce()
            elif picture_changed:
                self.async_write_ha_state()

        await self._restore_reports()
        for tracker in self._trackers:
            if (state := self.hass.states.get(tracker)) is not None:
                self._note_report(state, state.last_updated.timestamp())
        self._resolution = self._follow()
        self._update_picture()
        self.async_on_remove(async_track_state_change_event(self.hass, self._watched, _changed))
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_RESYNC.format(self._entry_id), self._announce))

    @property
    def _position(self) -> list[Any]:
        """Latitude, longitude and accuracy as last accepted from the followed tracker. Empty without coordinates."""
        fix = self._followed.fix if self._resolution.source and self._followed else []
        return fix[1:] if len(fix) == 4 else []

    @property
    def source_type(self) -> SourceType | str:
        """The followed tracker's own type, GPS when unknown."""
        return self._source_attributes().get("source_type", SourceType.GPS)

    @property
    def latitude(self) -> float | None:
        """Latitude of the followed tracker."""
        return self._position[0] if self._position else None

    @property
    def longitude(self) -> float | None:
        """Longitude of the followed tracker."""
        return self._position[1] if self._position else None

    @property
    def location_accuracy(self) -> float:
        """Accuracy of the followed tracker."""
        return (self._position[2] or 0) if self._position else 0

    @property
    def in_zones(self) -> list[str] | None:
        """The followed tracker's zones when it has no coordinates, such as a router tracker.

        None lets Home Assistant work out the zones from the coordinates.
        """
        if (self.latitude is not None and self.longitude is not None) or not self._resolution.source:
            return None
        state = self.hass.states.get(self._resolution.source)
        if state is None or state.state in UNUSABLE_STATES:
            return None
        if zones := state.attributes.get("in_zones"):
            return list(zones)
        if state.state == STATE_NOT_HOME:
            return []
        if state.state == STATE_HOME:
            return [ENTITY_ID_HOME]
        return [zone.entity_id for zone in self.hass.states.async_all(ZONE_DOMAIN) if zone.name == state.state]

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Show which tracker is followed, and why."""
        return {
            ATTR_ACTIVE_SOURCE: self._resolution.source,
            ATTR_REASON: self._resolution.reason,
            ATTR_SOURCES: self._watched,
        }
