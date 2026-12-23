"""The sensors of a redundant device tracker: who updated it, and when."""

from datetime import datetime

from homeassistant.components.sensor import RestoreSensor, SensorDeviceClass
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.dispatcher import async_dispatcher_connect
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import DOMAIN, SIGNAL_UPDATED


async def async_setup_entry(
    hass: HomeAssistant, entry: ConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    """Add the two sensors of this entry."""
    async_add_entities([LastUpdateSensor(entry), UpdatedBySensor(entry)])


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
        else:
            self._attr_native_value = None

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
            self._attr_native_value = dt_util.as_utc(reported)


class UpdatedBySensor(_RedundantSensor):
    """Which tracker produced the current position."""

    def __init__(self, entry: ConfigEntry) -> None:
        """Create the sensor."""
        super().__init__(entry, "updated_by")

    def _apply(self, source: str | None, reported: datetime | None) -> None:
        if source is not None:
            self._attr_native_value = source
