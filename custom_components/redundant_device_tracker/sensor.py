"""The sensors of a redundant device tracker: who updated it, when, and how long it moves or is stopped."""

from datetime import datetime, timedelta

from homeassistant.components.sensor import RestoreSensor, SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import PERCENTAGE, UnitOfTime
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_time_interval
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SIGNAL_MOVEMENT, SIGNAL_UPDATED


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the sensors of this entry."""
    async_add_entities(
        [
            LastUpdateSensor(entry),
            UpdatedBySensor(entry),
            MovementSinceSensor(entry, "moving_since", moving=True),
            MovementDurationSensor(entry, "moving_duration", moving=True),
            MovementSinceSensor(entry, "stopped_since", moving=False),
            MovementDurationSensor(entry, "stopped_duration", moving=False),
            MovingConfidenceSensor(entry),
        ]
    )


class _RedundantSensor(RestoreSensor):
    """Base: follows the announcements of the redundant tracker and keeps its last value across restarts."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, key: str) -> None:
        """Name the sensor after the entry's device."""
        self._entry_id = entry.entry_id
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name=entry.title)

    def _apply(self, source: str | None, reported: datetime | None) -> None:
        raise NotImplementedError

    async def async_added_to_hass(self) -> None:
        """Restore the last value, then follow the announcements."""
        if (last := await self.async_get_last_sensor_data()) is not None:
            self._attr_native_value = last.native_value

        @callback
        def _announced(source: str | None, reported: datetime | None) -> None:
            self._apply(source, reported)
            self.async_write_ha_state()

        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_UPDATED.format(self._entry_id), _announced))


class LastUpdateSensor(_RedundantSensor):
    """When the followed tracker last reported."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, entry: ConfigEntry) -> None:
        """Create the sensor."""
        super().__init__(entry, "last_update")

    def _apply(self, source: str | None, reported: datetime | None) -> None:
        if reported is not None:
            self._attr_native_value = reported


class UpdatedBySensor(_RedundantSensor):
    """Which tracker produced the current position."""

    def __init__(self, entry: ConfigEntry) -> None:
        """Create the sensor."""
        super().__init__(entry, "updated_by")

    def _apply(self, source: str | None, reported: datetime | None) -> None:
        if source is not None:
            self._attr_native_value = source


class _MovementSensor(SensorEntity):
    """Base: has a value while the thing moves, or while it is stopped. Unknown during the other one."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: ConfigEntry, key: str, *, moving: bool) -> None:
        """Remember which of the two states this sensor is about."""
        self._entry_id = entry.entry_id
        self._moving = moving
        self._since: datetime | None = None
        self._attr_unique_id = f"{entry.entry_id}_{key}"
        self._attr_translation_key = key
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name=entry.title)

    async def async_added_to_hass(self) -> None:
        """Follow the moving sensor."""

        @callback
        def _announced(moving: bool | None, since: datetime | None, _confidence: int | None) -> None:
            self._since = since if moving is self._moving else None
            self.async_write_ha_state()

        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_MOVEMENT.format(self._entry_id), _announced))


class MovementSinceSensor(_MovementSensor):
    """Since when it moves, or is stopped."""

    _attr_device_class = SensorDeviceClass.TIMESTAMP

    @property
    def native_value(self) -> datetime | None:
        """The start of the current state."""
        return self._since


class MovementDurationSensor(_MovementSensor):
    """For how many minutes it has been moving, or has been stopped."""

    _attr_device_class = SensorDeviceClass.DURATION
    _attr_native_unit_of_measurement = UnitOfTime.MINUTES

    @property
    def native_value(self) -> int | None:
        """Whole minutes since the start of the current state."""
        if self._since is None:
            return None
        return max(0, int((dt_util.utcnow() - self._since).total_seconds() // 60))

    async def async_added_to_hass(self) -> None:
        """Also count the minutes."""
        await super().async_added_to_hass()

        @callback
        def _tick(_now: datetime) -> None:
            self.async_write_ha_state()

        self.async_on_remove(async_track_time_interval(self.hass, _tick, timedelta(minutes=1)))


class MovingConfidenceSensor(SensorEntity):
    """How sure it is that the thing moves: 100 is surely moving, 0 is surely stopped."""

    _attr_has_entity_name = True
    _attr_native_unit_of_measurement = PERCENTAGE
    _attr_should_poll = False
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_translation_key = "moving_confidence"

    def __init__(self, entry: ConfigEntry) -> None:
        """Create the sensor."""
        self._entry_id = entry.entry_id
        self._attr_unique_id = f"{entry.entry_id}_moving_confidence"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry.entry_id)}, name=entry.title)

    async def async_added_to_hass(self) -> None:
        """Follow the moving sensor."""

        @callback
        def _announced(_moving: bool | None, _since: datetime | None, confidence: int | None) -> None:
            self._attr_native_value = confidence
            self.async_write_ha_state()

        self.async_on_remove(async_dispatcher_connect(self.hass, SIGNAL_MOVEMENT.format(self._entry_id), _announced))
