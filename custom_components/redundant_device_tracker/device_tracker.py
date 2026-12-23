"""The redundant device tracker."""

from collections.abc import Mapping
from typing import Any

from homeassistant.components.device_tracker import SourceType, TrackerEntity
from homeassistant.components.zone import DOMAIN as ZONE_DOMAIN
from homeassistant.components.zone import ENTITY_ID_HOME
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_HOME, STATE_NOT_HOME
from homeassistant.core import Event, EventStateChangedData, HomeAssistant, State, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect, async_dispatcher_send
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.util import dt as dt_util

from .const import ATTR_ACTIVE_SOURCE, ATTR_REASON, ATTR_SOURCES, CONF_ITEMS, DOMAIN, SIGNAL_RESYNC, SIGNAL_UPDATED
from .resolver import UNUSABLE_STATES, Item, Resolution, item_from_mapping, resolve


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the redundant tracker of this entry."""
    async_add_entities([RedundantTracker(entry)])


def _fix(state: State | None) -> tuple[Any, ...] | None:
    """What counts as a report of a tracker: its state or its position."""
    if state is None:
        return None
    attributes = state.attributes
    return (state.state, attributes.get("latitude"), attributes.get("longitude"), attributes.get("gps_accuracy"))


class RedundantTracker(TrackerEntity):
    """A device tracker that follows the tracker of its group that reported last, among the eligible ones."""

    _attr_has_entity_name = True
    _attr_name = None
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry) -> None:
        """Read the items from the entry."""
        self._items: list[Item] = [item_from_mapping(item) for item in entry.options.get(CONF_ITEMS, [])]
        self._trackers = {item.tracker for item in self._items}
        self._seen: dict[str, float] = {}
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
        return resolve(self._items, self._value_of, self._seen)

    def _source_attributes(self) -> Mapping[str, Any]:
        if self._resolution.source and (state := self.hass.states.get(self._resolution.source)):
            return state.attributes
        return {}

    @callback
    def _announce(self) -> None:
        """Tell the sensors which tracker produced the current position, and when it reported."""
        source = self._resolution.source
        reported = dt_util.utc_from_timestamp(self._seen[source]) if source in self._seen else None
        async_dispatcher_send(self.hass, SIGNAL_UPDATED.format(self._entry_id), source, reported)

    async def async_added_to_hass(self) -> None:
        """Follow the group."""

        @callback
        def _changed(event: Event[EventStateChangedData]) -> None:
            """Write when the choice changed, or when the followed tracker reported a new state or position.

            Updates of a tracker that is not followed, or of a condition that changed nothing, are ignored.
            Device trackers write every update, so writing on those would fake a new position.
            """
            entity_id = event.data["entity_id"]
            reported = entity_id in self._trackers and _fix(event.data["old_state"]) != _fix(event.data["new_state"])
            if reported:
                self._seen[entity_id] = event.time_fired.timestamp()
            resolution = self._resolve()
            choice_changed = resolution != self._resolution
            self._resolution = resolution
            if choice_changed or (reported and entity_id == resolution.source):
                self.async_write_ha_state()
                self._announce()

        for tracker in self._trackers:
            state = self.hass.states.get(tracker)
            if state is not None and state.state not in UNUSABLE_STATES:
                self._seen[tracker] = state.last_updated.timestamp()
        self._resolution = self._resolve()
        self.async_on_remove(async_track_state_change_event(self.hass, self._watched, _changed))
        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_RESYNC.format(self._entry_id), self._announce))

    @property
    def source_type(self) -> SourceType | str:
        """The followed tracker's own type, GPS when unknown."""
        return self._source_attributes().get("source_type", SourceType.GPS)

    @property
    def latitude(self) -> float | None:
        """Latitude of the followed tracker."""
        return self._source_attributes().get("latitude")

    @property
    def longitude(self) -> float | None:
        """Longitude of the followed tracker."""
        return self._source_attributes().get("longitude")

    @property
    def location_accuracy(self) -> float:
        """Accuracy of the followed tracker."""
        return self._source_attributes().get("gps_accuracy", 0)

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
