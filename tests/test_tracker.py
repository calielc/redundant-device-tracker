"""The redundant tracker end to end, through the config flow."""

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant, State
from homeassistant.data_entry_flow import FlowResultType, InvalidData
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_capture_events,
    mock_restore_cache_with_extra_data,
)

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

    # Eligible now, and it reports again: it is the latest.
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


async def test_condition_alone_switches_the_source(hass: HomeAssistant) -> None:
    await _setup(hass)
    hass.states.async_set(PHONE, "not_home", _gps(51.5100, 5.5100))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["active_source"] == TAG
    hass.states.async_set(BT, "on")
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["active_source"] == PHONE


async def test_last_position_stays_when_the_condition_ends(hass: HomeAssistant) -> None:
    """The phone disconnects at home. The tag still has an older position, on the road."""
    entry = await _setup(hass)

    def _shown() -> tuple[str, float]:
        attributes = hass.states.get(ENTITY).attributes
        return attributes["active_source"], attributes["latitude"]

    hass.states.async_set(BT, "on")
    hass.states.async_set(PHONE, "home", _gps(52.0000, 5.0000))
    await hass.async_block_till_done()
    last_update = hass.states.get("sensor.my_car_last_update").state
    hass.states.async_set(BT, "off")
    await hass.async_block_till_done()
    assert _shown() == (PHONE, 52.0000)
    assert hass.states.get(ENTITY).attributes["reason"] == "item 2: last position before its condition ended"

    # The phone walks away, first with a position that is not accurate. The car stays, also after a reload.
    hass.states.async_set(PHONE, "home", {**_gps(52.0001, 5.0000), "gps_accuracy": 50})
    await hass.async_block_till_done()
    hass.states.async_set(PHONE, "not_home", _gps(52.0500, 5.0000))
    await hass.async_block_till_done()
    assert _shown() == (PHONE, 52.0000)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert _shown() == (PHONE, 52.0000)
    assert hass.states.get("sensor.my_car_updated_by").state == PHONE
    assert hass.states.get("sensor.my_car_last_update").state == last_update

    # A less accurate position around the car adds nothing. A better one of the tag is followed.
    hass.states.async_set(TAG, "home", {**_gps(52.0001, 5.0000), "gps_accuracy": 50})
    await hass.async_block_till_done()
    assert _shown() == (PHONE, 52.0000)
    hass.states.async_set(TAG, "home", {**_gps(52.0001, 5.0000), "gps_accuracy": 4})
    await hass.async_block_till_done()
    assert _shown() == (TAG, 52.0001)


async def test_sensors_keep_their_values_while_no_tracker_has_data(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    by, at = "sensor.my_car_updated_by", "sensor.my_car_last_update"
    last_update = hass.states.get(at).state
    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).state == "unavailable"
    hass.states.async_set(TAG, "unavailable")
    hass.states.async_set(PHONE, "unavailable")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["active_source"] is None
    assert hass.states.get(by).state == TAG
    assert hass.states.get(at).state == last_update


async def test_changed_items_are_followed(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "pick_item"})
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"item": "2"})
    await hass.config_entries.options.async_configure(flow["flow_id"], {"tracker": PHONE, "remove": True})
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["sources"] == [TAG]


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


async def test_coming_back_with_the_same_position_is_not_a_report(hass: HomeAssistant) -> None:
    await _setup(hass)
    hass.states.async_set(BT, "on")
    hass.states.async_set(PHONE, "not_home", _gps(51.5100, 5.5100))
    await hass.async_block_till_done()
    for state in ("unavailable", "unknown"):
        hass.states.async_set(TAG, state)
        await hass.async_block_till_done()
        hass.states.async_set(TAG, "home", _gps(51.4657, 5.4855))
        await hass.async_block_till_done()
        assert hass.states.get(ENTITY).attributes["active_source"] == PHONE


async def test_reload_keeps_who_reported_last(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    hass.states.async_set(BT, "on")
    hass.states.async_set(PHONE, "not_home", _gps(51.5100, 5.5100))
    # A later write with only a new battery level is not a report, also not when the entry reloads.
    hass.states.async_set(TAG, "home", {**_gps(51.4657, 5.4855), "battery": 50})
    await hass.async_block_till_done()
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["active_source"] == PHONE


async def test_restart_keeps_who_reported_last(hass: HomeAssistant) -> None:
    tag, phone = _gps(51.4657, 5.4855), _gps(51.5100, 5.5100)
    stored = {
        "fixes": {TAG: ["home", 51.4657, 5.4855, 5], PHONE: ["not_home", 51.5100, 5.5100, 5]},
        "seen": {TAG: 100.0, PHONE: 200.0},
    }
    mock_restore_cache_with_extra_data(hass, [(State(ENTITY, "not_home"), stored)])
    items = [{"tracker": TAG}, {"tracker": PHONE}]
    entry = MockConfigEntry(domain=DOMAIN, title="My car", version=1, data={}, options={CONF_ITEMS: items})
    entry.add_to_hass(hass)
    hass.states.async_set(PHONE, "not_home", phone)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    # The integration of the tag loads later than this one.
    hass.states.async_set(TAG, "home", tag)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["active_source"] == PHONE

    # A real move of the tag is a report.
    hass.states.async_set(TAG, "home", _gps(51.4660, 5.4860))
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["active_source"] == TAG


async def test_picture_of_the_first_tracker_that_has_one(hass: HomeAssistant) -> None:
    await _setup(hass)
    assert "entity_picture" not in hass.states.get(ENTITY).attributes

    # The phone has a picture first, for example because the tag loads later.
    hass.states.async_set(PHONE, "not_home", {**_gps(51.4700, 5.4800), "entity_picture": "/phone.png"})
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["entity_picture"] == "/phone.png"
    last_update = hass.states.get("sensor.my_car_last_update").state
    hass.states.async_set(TAG, "home", {**_gps(51.4657, 5.4855), "entity_picture": "/car.png"})
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["entity_picture"] == "/car.png"
    assert hass.states.get("sensor.my_car_last_update").state == last_update

    # It stays the picture of the car while the phone is followed.
    hass.states.async_set(BT, "on")
    hass.states.async_set(PHONE, "not_home", {**_gps(51.5100, 5.5100), "entity_picture": "/phone.png"})
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["active_source"] == PHONE
    assert hass.states.get(ENTITY).attributes["entity_picture"] == "/car.png"


async def test_own_picture_wins_and_can_be_changed(hass: HomeAssistant) -> None:
    hass.states.async_set(TAG, "home", {**_gps(51.4657, 5.4855), "entity_picture": "/car.png"})
    setup = {"name": "My car", "tracker": TAG}
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**setup, "picture": "car.png"})
    assert result["errors"] == {"picture": "invalid_picture"}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {**setup, "picture": "/local/a.png"})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["entity_picture"] == "/local/a.png"

    # Changing the items keeps the picture.
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "add_item"})
    await hass.config_entries.options.async_configure(flow["flow_id"], {"tracker": PHONE})
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["entity_picture"] == "/local/a.png"

    # Another picture, and then none: back to the picture of the tag. The items stay.
    for answer, picture in (({"picture": "https://example.com/b.png"}, "https://example.com/b.png"), ({}, "/car.png")):
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "picture"})
        if answer:
            flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"picture": "b.png"})
            assert flow["errors"] == {"picture": "invalid_picture"}
        await hass.config_entries.options.async_configure(flow["flow_id"], answer)
        await hass.async_block_till_done()
        assert hass.states.get(ENTITY).attributes["entity_picture"] == picture
        assert entry.options[CONF_ITEMS] == [{"tracker": TAG}, {"tracker": PHONE}]


async def test_uploaded_picture(hass: HomeAssistant) -> None:
    entry = await _setup(hass)

    def _media(media_id: str) -> dict[str, object]:
        return {"media_content_id": media_id, "media_content_type": "image/png", "metadata": {}}

    async def _open() -> dict:
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        return await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "picture"})

    async def _suggested() -> dict:
        flow = await _open()
        hass.config_entries.options.async_abort(flow["flow_id"])
        return {str(key): key.description["suggested_value"] for key in flow["data_schema"].schema if key.description}

    upload = {"picture_upload": _media("media-source://image_upload/0a1b")}
    served = "/api/image/serve/0a1b/512x512"

    # The address of an image in another media folder expires, so it is refused.
    flow = await _open()
    flow = await hass.config_entries.options.async_configure(
        flow["flow_id"], {"picture_upload": _media("media-source://media_source/local/car.png")}
    )
    assert flow["errors"] == {"picture_upload": "not_uploaded"}

    await hass.config_entries.options.async_configure(flow["flow_id"], upload)
    await hass.async_block_till_done()
    assert hass.states.get(ENTITY).attributes["entity_picture"] == served
    assert await _suggested() == upload

    # With both fields filled in, the one that is new wins, whichever it is.
    both = {**upload, "picture": "/local/a.png"}
    for picture, suggested in (("/local/a.png", {"picture": "/local/a.png"}), (served, upload)):
        flow = await _open()
        await hass.config_entries.options.async_configure(flow["flow_id"], both)
        await hass.async_block_till_done()
        assert hass.states.get(ENTITY).attributes["entity_picture"] == picture
        assert await _suggested() == suggested
    assert entry.options[CONF_ITEMS] == ITEMS


async def test_zone_change_without_coordinates_is_a_report(hass: HomeAssistant) -> None:
    zone = {"latitude": 51.0, "longitude": 5.0, "radius": 100, "passive": False, "friendly_name": "Work"}
    hass.states.async_set("zone.a", "0", zone)
    hass.states.async_set("zone.b", "0", zone)
    await _setup(hass)
    for zone_id in ("zone.a", "zone.b"):
        hass.states.async_set(TAG, "Work", {"source_type": "router", "in_zones": [zone_id]})
        await hass.async_block_till_done()
        assert hass.states.get(ENTITY).attributes["in_zones"] == [zone_id]


async def test_sensors_say_who_updated_and_when(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to("2026-01-01T10:00:00+00:00")
    await _setup(hass)
    by, at = "sensor.my_car_updated_by", "sensor.my_car_last_update"
    assert hass.states.get(by).state == TAG
    assert hass.states.get(at).state == "2026-01-01T10:00:00+00:00"
    freezer.move_to("2026-01-01T10:05:00+00:00")
    hass.states.async_set(BT, "on")
    hass.states.async_set(PHONE, "not_home", _gps(51.5100, 5.5100))
    await hass.async_block_till_done()
    assert hass.states.get(by).state == PHONE
    assert hass.states.get(at).state == "2026-01-01T10:05:00+00:00"


async def test_items_are_listed_with_names_and_ids(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    hass.states.async_set(TAG, "home", {**_gps(51.4657, 5.4855), "friendly_name": "Car tag"})
    hass.states.async_set(BT, "off", {"friendly_name": "Connected to car"})
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    # The phone has no friendly name: only its ID is shown.
    assert flow["description_placeholders"]["items"] == (
        f"1. Car tag `{TAG}`\n2. `{PHONE}` when Connected to car `{BT}` is on"
    )
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "pick_item"})
    options = flow["data_schema"].schema["item"].config["options"]
    assert [option["label"] for option in options] == [
        f"1. Car tag [{TAG}]",
        f"2. {PHONE} when Connected to car [{BT}] is on",
    ]


async def test_own_tracker_cannot_be_an_item(hass: HomeAssistant) -> None:
    entry = await _setup(hass)
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "add_item"})
    with pytest.raises(InvalidData):
        await hass.config_entries.options.async_configure(flow["flow_id"], {"tracker": ENTITY})


async def test_config_flow_options_and_delete(hass: HomeAssistant) -> None:
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"name": "My car", "tracker": TAG})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    entry = result["result"]
    assert entry.options[CONF_ITEMS] == [{"tracker": TAG}]

    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert flow["type"] is FlowResultType.MENU
    assert flow["menu_options"] == ["add_item", "pick_item", "type", "thresholds", "picture"]
    assert flow["description_placeholders"]["items"] == f"1. `{TAG}`"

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


async def test_less_accurate_position_in_the_same_range_is_ignored(hass: HomeAssistant) -> None:
    await _setup(hass)
    last_update = hass.states.get("sensor.my_car_last_update").state

    def _report(tracker: str, north: float, accuracy: float) -> None:
        position = {**_gps(52.0 + north / 111_200, 5.0), "gps_accuracy": accuracy}
        hass.states.async_set(tracker, "home", position)

    async def _position() -> tuple[str, int, float]:
        await hass.async_block_till_done()
        attributes = hass.states.get(ENTITY).attributes
        north = round((attributes["latitude"] - 52.0) * 111_200)
        return attributes["active_source"], north, attributes["gps_accuracy"]

    # From the followed tracker itself, and from another one. The known position is 5 m accurate.
    _report(TAG, 0, 5)
    await hass.async_block_till_done()
    _report(TAG, 40, 50)
    assert await _position() == (TAG, 0, 5)
    hass.states.async_set(BT, "on")
    await hass.async_block_till_done()
    _report(TAG, 1, 1)
    _report(PHONE, 60, 80)
    assert await _position() == (TAG, 1, 1)
    assert hass.states.get("sensor.my_car_updated_by").state == TAG
    assert hass.states.get("sensor.my_car_last_update").state >= last_update

    # Out of range, or more accurate: it counts.
    _report(PHONE, 100, 80)
    assert await _position() == (PHONE, 100, 80)
    _report(TAG, 90, 10)
    assert await _position() == (TAG, 90, 10)
