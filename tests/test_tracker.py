"""The redundant tracker end to end, through the config flow."""

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry, async_capture_events

from custom_components.redundant_device_tracker.const import CONF_ITEMS, DOMAIN
from custom_components.redundant_device_tracker.device_tracker import RedundantTracker

TAG = "device_tracker.car_tag"
PHONE = "device_tracker.ben_phone"
BT = "binary_sensor.car_bluetooth"
ENTITY = "device_tracker.my_car"
ITEMS = [{"tracker": TAG}, {"tracker": PHONE, "entity": BT, "state": "on"}]


def _gps(latitude: float, longitude: float) -> dict[str, object]:
    return {"latitude": latitude, "longitude": longitude, "gps_accuracy": 5, "source_type": "gps"}


async def _setup(hass: HomeAssistant) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="My car", version=1, data={}, options={CONF_ITEMS: ITEMS})
    entry.add_to_hass(hass)
    hass.states.async_set(TAG, "home", _gps(51.4657, 5.4855))
    hass.states.async_set(PHONE, "not_home", _gps(51.4700, 5.4800))
    hass.states.async_set(BT, "off")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


async def test_last_report_among_eligible_wins(hass: HomeAssistant) -> None:
    await _setup(hass)
    state = hass.states.get(ENTITY)
    assert state.attributes["active_source"] == TAG

    # The phone is not eligible while the Bluetooth sensor is off: the tag is followed, whatever the phone does.
    hass.states.async_set(PHONE, "not_home", _gps(51.5000, 5.5000))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["active_source"] == TAG
    assert hass.states.get(ENTITY).attributes["latitude"] == 51.4657

    # Eligible now, but it reported before the tag did? It reports again, and it is the latest.
    hass.states.async_set(BT, "on")
    await hass.async_block_till_done()
    hass.states.async_set(PHONE, "not_home", _gps(51.5100, 5.5100))
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY)
    assert state.attributes["active_source"] == PHONE
    assert state.attributes["latitude"] == 51.5100

    # A new fix of the tag is the latest report now.
    hass.states.async_set(TAG, "home", _gps(51.4660, 5.4860))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["active_source"] == TAG
    assert hass.states.get(ENTITY).attributes["latitude"] == 51.4660


async def test_identical_rewrites_are_not_reports(hass: HomeAssistant) -> None:
    await _setup(hass)
    hass.states.async_set(BT, "on")
    hass.states.async_set(PHONE, "not_home", _gps(51.5100, 5.5100))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["active_source"] == PHONE

    # The tag writes the same fix again, as the real one does every two minutes. The phone stays the latest report.
    hass.states.async_set(TAG, "home", {**_gps(51.4657, 5.4855), "battery": 50})
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["active_source"] == PHONE


async def test_only_the_followed_tracker_updates_the_redundant_one(hass: HomeAssistant) -> None:
    await _setup(hass)
    events = async_capture_events(hass, "state_changed")
    hass.states.async_set(PHONE, "not_home", _gps(51.5000, 5.5000))  # not eligible
    await hass.async_block_till_done()
    assert not [e for e in events if e.data["entity_id"] == ENTITY]


@pytest.mark.parametrize(
    ("source_state", "attributes", "expected_state", "expected_zones"),
    [
        ("home", {}, "home", ["zone.home"]),
        ("not_home", {}, "not_home", []),
        ("Work", {}, "Work", ["zone.office"]),
        ("Work", {"in_zones": ["zone.office"]}, "Work", ["zone.office"]),
        ("No such zone", {}, "not_home", []),
    ],
)
async def test_source_without_coordinates_gives_its_zone(
    hass: HomeAssistant,
    source_state: str,
    attributes: dict[str, object],
    expected_state: str,
    expected_zones: list[str],
) -> None:
    zone = {"latitude": 51.0, "longitude": 5.0, "radius": 100, "passive": False}
    hass.states.async_set("zone.home", "0", {**zone, "friendly_name": "Home"})
    hass.states.async_set("zone.office", "0", {**zone, "friendly_name": "Work"})
    await _setup(hass)
    hass.states.async_set(TAG, source_state, {"source_type": "router", **attributes})
    await hass.async_block_till_done()
    state = hass.states.get(ENTITY)
    assert state.state == expected_state
    assert state.attributes["in_zones"] == expected_zones


def test_no_deprecated_location_name() -> None:
    assert "location_name" not in RedundantTracker.__dict__


async def test_sensors_say_who_updated_and_when(hass: HomeAssistant) -> None:
    await _setup(hass)
    by, at = "sensor.my_car_updated_by", "sensor.my_car_last_update"
    assert hass.states.get(by).state == TAG
    first = hass.states.get(at).state
    hass.states.async_set(BT, "on")
    hass.states.async_set(PHONE, "not_home", _gps(51.5100, 5.5100))
    await hass.async_block_till_done()
    assert hass.states.get(by).state == PHONE
    assert hass.states.get(at).state >= first


async def test_config_flow_options_and_delete(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"name": "My car", "tracker": TAG})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.options[CONF_ITEMS] == [{"tracker": TAG}]

    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert flow["type"] is FlowResultType.MENU
    assert flow["menu_options"] == ["add_item", "pick_item"]
    assert flow["description_placeholders"]["items"] == f"1. {TAG}"

    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "add_item"})
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"tracker": PHONE, "entity": BT})
    assert flow["errors"] == {"state": "state_required"}
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"tracker": PHONE, "state": "on"})
    assert flow["errors"] == {"entity": "entity_required"}
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"tracker": PHONE, "entity": BT, "attribute": "connected", "state": "on"}
    )
    assert flow["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_ITEMS] == [
        {"tracker": TAG},
        {"tracker": PHONE, "entity": BT, "attribute": "connected", "state": "on"},
    ]

    # Change item 2: drop the attribute.
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "pick_item"})
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"item": "2"})
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"tracker": PHONE, "entity": BT, "state": "on", "remove": False}
    )
    assert entry.options[CONF_ITEMS][1] == {"tracker": PHONE, "entity": BT, "state": "on"}

    # Remove item 1.
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "pick_item"})
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"item": "1"})
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"tracker": TAG, "remove": True})
    assert flow["type"] is FlowResultType.CREATE_ENTRY
    assert entry.options[CONF_ITEMS] == [{"tracker": PHONE, "entity": BT, "state": "on"}]
