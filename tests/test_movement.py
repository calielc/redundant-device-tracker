"""The moving sensor and its duration, with a real trip to a car park as the scenario."""

import json
from datetime import timedelta
from pathlib import Path
from typing import Any

import pytest
from freezegun.api import FrozenDateTimeFactory
from homeassistant.core import HomeAssistant, State
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import (
    MockConfigEntry,
    async_fire_time_changed,
    mock_restore_cache_with_extra_data,
)

from custom_components.redundant_device_tracker import motion
from custom_components.redundant_device_tracker.config_flow import GRAY_AREA, THRESHOLDS
from custom_components.redundant_device_tracker.const import CONF_ITEMS, DOMAIN
from custom_components.redundant_device_tracker.motion import Motion
from custom_components.redundant_device_tracker.profile import default_thresholds

TAG = "device_tracker.car_tag"
BEN, BEN_BT, BEN_ACTIVITY = "device_tracker.ben_phone", "binary_sensor.ben_car", "sensor.ben_activity"
ANNA, ANNA_BT = "device_tracker.anna_phone", "binary_sensor.anna_car"
BEN_ITEM = {
    "tracker": BEN,
    "entity": BEN_BT,
    "state": "on",
    "moving_entity": BEN_ACTIVITY,
    "moving_state": "in_vehicle",
}
ANNA_ITEM = {"tracker": ANNA, "entity": ANNA_BT, "state": "on", "moving_entity": ANNA_BT, "moving_state": "on"}
ITEMS = [{"tracker": TAG}, BEN_ITEM, ANNA_ITEM]
MOVING = "binary_sensor.my_car_moving"
START = "2026-01-01T10:00:00+00:00"


async def _setup(hass: HomeAssistant, items: list[dict[str, str]] = ITEMS) -> MockConfigEntry:
    entry = MockConfigEntry(domain=DOMAIN, title="My car", version=1, data={}, options={CONF_ITEMS: items})
    entry.add_to_hass(hass)
    if hass.states.get(TAG) is None:
        hass.states.async_set(TAG, "home")
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry


def _at(hass: HomeAssistant, meters: int, tracker: str = TAG, **attributes: object) -> None:
    """Report a position this far north of the car park."""
    position = {"latitude": 52.0 + meters / 111_200, "longitude": 5.0, "gps_accuracy": 10}
    hass.states.async_set(tracker, "not_home", {**position, **attributes})


def _duration(hass: HomeAssistant) -> str:
    """The duration of the current state. The sensors of the other state are unknown."""
    moving = hass.states.get(MOVING)
    now, other = ("moving", "stopped") if moving.state == "on" else ("stopped", "moving")
    for sensor in ("since", "duration"):
        assert hass.states.get(f"sensor.my_car_{other}_{sensor}").state == "unknown"
    since = hass.states.get(f"sensor.my_car_{now}_since").state
    expected = moving.attributes["since"]
    assert since == (expected.replace(microsecond=0).isoformat() if expected else "unknown")
    return hass.states.get(f"sensor.my_car_{now}_duration").state


async def _set(hass: HomeAssistant, entity_id: str, state: str) -> str:
    hass.states.async_set(entity_id, state)
    await hass.async_block_till_done()
    return hass.states.get(MOVING).state


async def test_trip(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(START)
    _at(hass, 0)
    hass.states.async_set(BEN_BT, "off")
    hass.states.async_set(BEN_ACTIVITY, "walking")
    await _setup(hass)
    assert hass.states.get(MOVING).state == "off"

    # In another vehicle, or connected but not driving yet: parked.
    assert await _set(hass, BEN_ACTIVITY, "in_vehicle") == "off"
    assert await _set(hass, BEN_ACTIVITY, "walking") == "off"
    assert await _set(hass, BEN_BT, "on") == "off"

    freezer.tick(timedelta(minutes=5))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert _duration(hass) == "5"

    assert await _set(hass, BEN_ACTIVITY, "in_vehicle") == "on"
    assert _duration(hass) == "0"
    since = hass.states.get(MOVING).attributes["since"]

    # A traffic light, and a phone without data for a moment.
    freezer.tick(timedelta(minutes=2))
    for activity in ("still", "unknown", "in_vehicle", "unknown"):
        assert await _set(hass, BEN_ACTIVITY, activity) == "on"
    for bluetooth in ("unavailable", "on"):
        assert await _set(hass, BEN_BT, bluetooth) == "on"
    assert hass.states.get(MOVING).attributes["since"] == since

    assert await _set(hass, BEN_BT, "off") == "off"
    assert _duration(hass) == "0"
    assert hass.states.get(MOVING).attributes["since"] > since


async def test_moves_until_the_last_phone_disconnects(hass: HomeAssistant) -> None:
    await _setup(hass)
    assert await _set(hass, ANNA_BT, "on") == "on"
    await _set(hass, BEN_BT, "on")
    await _set(hass, BEN_ACTIVITY, "in_vehicle")
    assert await _set(hass, ANNA_BT, "off") == "on"
    assert await _set(hass, BEN_BT, "off") == "off"


async def test_options_add_and_remove_a_rule(hass: HomeAssistant) -> None:
    entry = await _setup(hass, [{"tracker": TAG}])
    assert hass.states.get(MOVING).state == "unknown"
    assert _duration(hass) == "unknown"

    async def _open(step: str) -> str:
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": step})
        return flow["flow_id"]

    flow_id = await _open("add_item")
    condition = {"tracker": BEN, "entity": BEN_BT, "state": "on"}
    flow = await hass.config_entries.options.async_configure(flow_id, {**condition, "moving_entity": BEN_ACTIVITY})
    assert flow["errors"] == {"moving_state": "state_required"}
    flow = await hass.config_entries.options.async_configure(flow_id, {**condition, "moving_state": "in_vehicle"})
    assert flow["errors"] == {"moving_entity": "entity_required"}
    await hass.config_entries.options.async_configure(flow_id, BEN_ITEM)
    await hass.async_block_till_done()
    assert entry.options[CONF_ITEMS][1] == BEN_ITEM

    flow = await hass.config_entries.options.async_init(entry.entry_id)
    assert flow["description_placeholders"]["items"].endswith(f"is on, moving when `{BEN_ACTIVITY}` is in_vehicle")
    hass.config_entries.options.async_abort(flow["flow_id"])

    flow_id = await _open("pick_item")
    await hass.config_entries.options.async_configure(flow_id, {"item": "2"})
    await hass.config_entries.options.async_configure(flow_id, condition)
    assert "moving_entity" not in entry.options[CONF_ITEMS][1]


async def _later(hass: HomeAssistant, freezer: FrozenDateTimeFactory, minutes: int, meters: int | None = None) -> str:
    """Let time pass, and let the tag report a position."""
    freezer.tick(timedelta(minutes=minutes))
    if meters is not None:
        _at(hass, meters)
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    return hass.states.get(MOVING).state


def _since(hass: HomeAssistant) -> str:
    return hass.states.get(MOVING).attributes["since"].strftime("%H:%M")


async def test_positions_alone(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(START)
    _at(hass, 0)
    await _setup(hass, [{"tracker": TAG}])
    # Scatter, and one wrong position.
    for meters in (120, -110, 4000, 60):
        assert await _later(hass, freezer, 5, meters) == "off"
    assert _since(hass) == "10:00"

    # It leaves. The second far position shows it. The first was 510 m from the middle of the scatter: a minute away.
    assert await _later(hass, freezer, 10, 540) == "off"
    assert await _later(hass, freezer, 2, 2000) == "on"
    assert hass.states.get(MOVING).attributes["reason"] == "position"
    assert _since(hass) == "10:28"
    assert _duration(hass) == "3"

    # It arrives at 10:34. The next position there shows that it is parked since then.
    assert await _later(hass, freezer, 2, 5000) == "on"
    assert await _later(hass, freezer, 10, 5050) == "off"
    assert _since(hass) == "10:34"
    assert _duration(hass) == "10"


async def test_repeated_position_is_not_a_stop(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(START)
    _at(hass, 0)
    await _setup(hass, [{"tracker": TAG}])
    await _later(hass, freezer, 5, 5000)
    for minute in (7, 9):
        freezer.tick(timedelta(minutes=2))
        _at(hass, 5000, location_time=f"2026-01-01T10:0{minute}:00+00:00")
        await hass.async_block_till_done()
        assert hass.states.get(MOVING).attributes["since"].strftime("%H:%M") == "10:00"
    assert await _later(hass, freezer, 2, 9000) == "on"


async def test_silence_ends_a_trip(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(START)
    _at(hass, 0)
    await _setup(hass, [{"tracker": TAG}])
    await _later(hass, freezer, 5, 1000)
    assert await _later(hass, freezer, 5, 3000) == "on"
    assert await _later(hass, freezer, 14) == "on"
    assert await _later(hass, freezer, 1) == "off"
    assert _since(hass) == "10:10"


async def test_phone_position_counts_only_while_connected(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(START)
    _at(hass, 0)
    hass.states.async_set(BEN_BT, "off")
    await _setup(hass, [{"tracker": TAG}, {"tracker": BEN, "entity": BEN_BT, "state": "on"}])
    for meters in (1000, 3000, 5000):
        _at(hass, meters, BEN)
        assert await _later(hass, freezer, 2) == "off"
    _at(hass, 0, BEN)
    await _set(hass, BEN_BT, "on")
    for meters in (1000, 3000):
        freezer.tick(timedelta(minutes=2))
        _at(hass, meters, BEN)
        await hass.async_block_till_done()
    assert hass.states.get(MOVING).state == "on"


async def test_rule_ends_the_trip_and_old_tag_positions_are_ignored(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    freezer.move_to(START)
    _at(hass, 0)
    _at(hass, 0, BEN)
    await _setup(hass)
    await _later(hass, freezer, 5)
    await _set(hass, BEN_BT, "on")
    assert await _set(hass, BEN_ACTIVITY, "in_vehicle") == "on"
    assert hass.states.get(MOVING).attributes["reason"] == "rule"
    freezer.tick(timedelta(minutes=5))
    _at(hass, 3000, BEN)
    assert await _set(hass, BEN_BT, "off") == "off"
    assert _since(hass) == "10:10"
    # The tag reports late, twice, with positions that were measured before it parked.
    for measured in ("2026-01-01T10:07:00+00:00", "2026-01-01T10:08:00+00:00"):
        freezer.tick(timedelta(minutes=1))
        _at(hass, 1500, location_time=measured)
        await hass.async_block_till_done()
    assert await _later(hass, freezer, 5, 3100) == "off"
    assert _since(hass) == "10:10"


async def test_reload_keeps_everything(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(START)
    _at(hass, 0)
    entry = await _setup(hass)
    await _later(hass, freezer, 5, 1000)
    assert await _later(hass, freezer, 5, 3000) == "on"
    since = _since(hass)
    assert await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()
    assert hass.states.get(MOVING).state == "on"
    assert _since(hass) == since


async def test_restart_during_a_drive(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(START)
    rule = [BEN, BEN_BT, None, "on", BEN_ACTIVITY, "in_vehicle"]
    stored = {
        "rules": [rule],
        "since": 1767261600.0 - 600,
        "sign": 1767261600.0 - 120,
        "moving": True,
        "motion": Motion().as_dict(),
    }  # ten minutes before START
    mock_restore_cache_with_extra_data(hass, [(State(MOVING, "on"), stored)])
    # The phone loads later than this integration.
    await _setup(hass)
    assert hass.states.get(MOVING).state == "on"
    assert _duration(hass) == "10"
    assert await _set(hass, BEN_BT, "off") == "off"
    assert _duration(hass) == "2"  # the last sign of moving was before the restart


async def test_restart_after_the_rule_was_removed(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(START)
    rule = [BEN, BEN_BT, None, "on", BEN_ACTIVITY, "in_vehicle"]
    stored = {"rules": [rule], "since": 100.0, "sign": 200.0, "moving": True, "motion": Motion().as_dict()}
    mock_restore_cache_with_extra_data(hass, [(State(MOVING, "on"), stored)])
    await _setup(hass, [ANNA_ITEM])
    assert hass.states.get(MOVING).state == "off"
    assert _duration(hass) == "0"


@pytest.mark.parametrize(("kind", "state"), [("car", "off"), ("person", "on"), (None, "off")])
async def test_type_decides_what_is_far(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, kind: str | None, state: str
) -> None:
    """200 m is scatter for a car and a walk for a person. An entry from before the types still works."""
    freezer.move_to(START)
    _at(hass, 0)
    options = {CONF_ITEMS: [{"tracker": TAG}], **({"type": kind} if kind else {})}
    entry = MockConfigEntry(domain=DOMAIN, title="My car", version=1, data={}, options=options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    await _later(hass, freezer, 3, 120)
    assert await _later(hass, freezer, 3, 240) == state


async def test_type_is_asked_and_can_be_changed(hass: HomeAssistant) -> None:
    _at(hass, 0)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "user"})
    answers = {"name": "My car", "type": "car", "tracker": TAG}
    result = await hass.config_entries.flow.async_configure(result["flow_id"], answers)
    entry = result["result"]
    await hass.async_block_till_done()
    assert hass.states.get("device_tracker.my_car").attributes["icon"] == "mdi:car"

    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "type"})
    await hass.config_entries.options.async_configure(flow["flow_id"], {"type": "boat"})
    await hass.async_block_till_done()
    assert entry.options == {CONF_ITEMS: [{"tracker": TAG}], "type": "boat"}
    assert hass.states.get("device_tracker.my_car").attributes["icon"] == "mdi:sail-boat"


def test_every_type_has_a_name() -> None:
    strings = json.loads((Path(motion.__file__).parent / "strings.json").read_text(encoding="utf-8"))
    assert list(strings["selector"]["type"]["options"]) == list(motion.PROFILES)


async def _start_drive(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """Drive from 10:00 on, with the phone connected."""
    freezer.move_to(START)
    _at(hass, 0)
    _at(hass, 0, BEN)
    await _setup(hass)
    await _set(hass, BEN_BT, "on")
    assert await _set(hass, BEN_ACTIVITY, "in_vehicle") == "on"


async def test_stopped_covers_the_time_nobody_knew(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await _start_drive(hass, freezer)
    freezer.tick(timedelta(minutes=10))
    assert await _set(hass, BEN_ACTIVITY, "unknown") == "on"
    freezer.tick(timedelta(minutes=5))
    assert await _set(hass, BEN_BT, "off") == "off"
    assert _since(hass) == "10:10"
    assert _duration(hass) == "5"


async def test_position_is_a_later_sign_than_the_rule(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await _start_drive(hass, freezer)
    freezer.tick(timedelta(minutes=10))
    await _set(hass, BEN_ACTIVITY, "unknown")
    for meters in (2000, 4000):  # still on its way, last at 10:14
        freezer.tick(timedelta(minutes=2))
        _at(hass, meters, BEN)
        await hass.async_block_till_done()
    freezer.tick(timedelta(minutes=3))
    assert await _set(hass, BEN_BT, "off") == "off"
    assert _since(hass) == "10:14"


async def test_connected_without_any_sign_of_moving(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await _start_drive(hass, freezer)
    assert await _later(hass, freezer, 30) == "on"  # the rule is still true
    await _set(hass, BEN_ACTIVITY, "still")
    assert await _later(hass, freezer, 14) == "on"
    assert await _later(hass, freezer, 1) == "off"
    assert _since(hass) == "10:30"
    assert _duration(hass) == "15"
    # It drives on, still connected.
    assert await _set(hass, BEN_ACTIVITY, "in_vehicle") == "on"
    assert _duration(hass) == "0"


def _confidence(hass: HomeAssistant) -> int:
    return int(hass.states.get("sensor.my_car_moving_confidence").state)


async def test_confidence_from_positions(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(START)
    _at(hass, 0)
    await _setup(hass, [{"tracker": TAG}])
    seen = [_confidence(hass)]
    # Two more at home, a wrong one, back, and then a trip that goes silent, and is confirmed later.
    for meters in (20, 40, 4000, 30, 1000, 3000):
        await _later(hass, freezer, 5, meters)
        seen.append(_confidence(hass))
    assert seen == [10, 10, 0, 50, 0, 50, 70]
    await _later(hass, freezer, 9)
    assert _confidence(hass) == 48
    assert await _later(hass, freezer, 6) == "off"
    assert _confidence(hass) == 20
    await _later(hass, freezer, 5, 3050)
    assert _confidence(hass) == 10


async def test_confidence_from_a_rule(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await _start_drive(hass, freezer)
    assert _confidence(hass) == 100
    await _set(hass, BEN_ACTIVITY, "unknown")
    assert _confidence(hass) == 60
    assert await _later(hass, freezer, 9) == "on"
    assert _confidence(hass) == 48
    await _set(hass, BEN_ACTIVITY, "in_vehicle")
    assert _confidence(hass) == 100
    await _set(hass, BEN_ACTIVITY, "still")
    assert await _later(hass, freezer, 15) == "off"
    assert _confidence(hass) == 20


async def test_thresholds_can_be_moved(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(START)
    _at(hass, 0)
    entry = MockConfigEntry(
        domain=DOMAIN, title="My car", version=1, data={}, options={CONF_ITEMS: [{"tracker": TAG}], "type": "car"}
    )
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)

    async def _change(step: str, answers: dict[str, Any]) -> dict[str, Any]:
        flow = await hass.config_entries.options.async_init(entry.entry_id)
        flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": step})
        await hass.config_entries.options.async_configure(flow["flow_id"], answers)
        await hass.async_block_till_done()
        return {key: value for key, value in entry.options.items() if key != CONF_ITEMS}

    car: dict[str, Any] = {"range_meters": 200, "stop_minutes": 2, "silence_minutes": 15, "speed_kmh": 30}
    car["gray_area"] = {"stopped_below": 40, "moving_above": 60}
    # Only what differs from the type is stored.
    assert await _change("thresholds", car) == {"type": "car"}
    changed = {"range_meters": 100, "silence_minutes": 5}
    assert await _change("thresholds", {**car, **changed}) == {"type": "car", "thresholds": changed}

    # 200 m is now a trip for the car, and 5 minutes of silence end it.
    await _later(hass, freezer, 3, 120)
    assert await _later(hass, freezer, 3, 240) == "on"
    assert await _later(hass, freezer, 4) == "on"
    assert await _later(hass, freezer, 1) == "off"

    # The same type keeps them, another type has its own.
    assert await _change("type", {"type": "car"}) == {"type": "car", "thresholds": changed}
    assert await _change("type", {"type": "boat"}) == {"type": "boat"}


def test_every_type_fits_the_sliders() -> None:
    for kind in motion.PROFILES:
        for key, value in default_thresholds(kind).items():
            low, high, step, _unit = {**THRESHOLDS, **GRAY_AREA}[key]
            assert low <= value <= high
            assert (value - low) % step == 0


async def _setup_edges(hass: HomeAssistant, freezer: FrozenDateTimeFactory, **edges: int) -> None:
    freezer.move_to(START)
    _at(hass, 0)
    options = {CONF_ITEMS: [{"tracker": TAG}], "type": "car", "thresholds": edges}
    entry = MockConfigEntry(domain=DOMAIN, title="My car", version=1, data={}, options=options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


async def test_gray_area_keeps_the_last_state(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """The same doubt means stopped before a trip, and moving during one."""
    await _setup_edges(hass, freezer)
    assert await _later(hass, freezer, 5, 1000) == "off"
    assert _confidence(hass) == 50
    assert await _later(hass, freezer, 2, 3000) == "on"
    assert await _later(hass, freezer, 7) == "on"
    assert 40 < _confidence(hass) < 60
    assert await _later(hass, freezer, 8) == "off"
    assert _since(hass) == "10:07"  # where the gray area began


async def test_higher_edge_needs_more_positions(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await _setup_edges(hass, freezer, moving_above=70)
    await _later(hass, freezer, 5, 1000)
    assert await _later(hass, freezer, 2, 3000) == "off"
    assert _since(hass) == "10:00"
    assert await _later(hass, freezer, 2, 5000) == "on"
    assert _since(hass) == "10:03"  # 1000 m at 30 km/h before the first far position


async def test_lower_edge_waits_longer(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await _setup_edges(hass, freezer, stopped_below=30)
    await _later(hass, freezer, 5, 1000)
    await _later(hass, freezer, 2, 3000)
    assert await _later(hass, freezer, 20) == "on"
    assert await _later(hass, freezer, 3) == "off"
    assert _since(hass) == "10:07"


async def test_rule_after_a_far_position_counts_from_there(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(START)
    _at(hass, 0)
    await _setup(hass)
    assert await _later(hass, freezer, 5, 1000) == "off"
    freezer.tick(timedelta(minutes=2))
    await _set(hass, BEN_BT, "on")
    assert await _set(hass, BEN_ACTIVITY, "in_vehicle") == "on"
    assert _since(hass) == "10:03"


@pytest.mark.parametrize(
    ("kind", "after_two", "minutes_to_stop"), [("car", "on", 15), ("person", "on", 8), ("boat", "off", 45)]
)
async def test_gray_area_depends_on_the_type(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, kind: str, after_two: str, minutes_to_stop: int
) -> None:
    freezer.move_to(START)
    _at(hass, 0)
    options = {CONF_ITEMS: [{"tracker": TAG}], "type": kind}
    entry = MockConfigEntry(domain=DOMAIN, title="My car", version=1, data={}, options=options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    await _later(hass, freezer, 5, 1000)
    assert await _later(hass, freezer, 2, 3000) == after_two
    assert await _later(hass, freezer, 2, 5000) == "on"
    assert await _later(hass, freezer, minutes_to_stop - 2) == "on"
    assert await _later(hass, freezer, 2) == "off"
    assert _since(hass) == "10:09"


async def test_gray_area_dialog(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await _setup_edges(hass, freezer, stopped_below=30)
    entry = hass.config_entries.async_entries(DOMAIN)[0]
    flow = await hass.config_entries.options.async_init(entry.entry_id)
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], {"next_step_id": "thresholds"})
    assert flow["description_placeholders"]["bar"] == "██████░░░░░░████████"

    crossed = {"gray_area": {"stopped_below": 70, "moving_above": 60}}
    flow = await hass.config_entries.options.async_configure(flow["flow_id"], crossed)
    assert flow["errors"] == {"base": "edges_crossed"}

    # The whole scale can be used.
    whole = {"stopped_below": 0, "moving_above": 100}
    await hass.config_entries.options.async_configure(flow["flow_id"], {"gray_area": whole})
    await hass.async_block_till_done()
    assert entry.options["thresholds"] == whole


async def test_one_far_position_can_be_enough(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await _setup_edges(hass, freezer, moving_above=45)
    assert await _later(hass, freezer, 5, 1000) == "on"
    assert _since(hass) == "10:03"
    # It was wrong: it never left.
    assert await _later(hass, freezer, 2, 0) == "off"
    assert _since(hass) == "10:00"
    # Without a second one, it does not stay on forever.
    assert await _later(hass, freezer, 2, 1000) == "on"
    assert await _later(hass, freezer, 15) == "off"


async def test_rule_counts_with_the_highest_edge(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(START)
    _at(hass, 0)
    rule = {"tracker": TAG, "moving_entity": BEN_ACTIVITY, "moving_state": "in_vehicle"}
    options = {CONF_ITEMS: [rule], "thresholds": {"moving_above": 100}}
    entry = MockConfigEntry(domain=DOMAIN, title="My car", version=1, data={}, options=options)
    entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(entry.entry_id)
    assert await _set(hass, BEN_ACTIVITY, "in_vehicle") == "on"


async def _home(hass: HomeAssistant, meters: float) -> None:
    """Put the home zone at this distance, on the same line as the positions. Its radius is 100 m."""
    _at(hass, meters, "device_tracker.home")
    position = hass.states.get("device_tracker.home").attributes
    assert await async_setup_component(hass, "zone", {})
    await hass.config.async_update(latitude=position["latitude"], longitude=position["longitude"])
    await hass.async_block_till_done()
    assert hass.states.get("zone.home").attributes["latitude"] == position["latitude"]


async def test_one_position_at_home_ends_the_trip(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await _setup_edges(hass, freezer)
    await _home(hass, 5000)
    await _later(hass, freezer, 5, 1000)
    assert await _later(hass, freezer, 2, 3000) == "on"
    assert await _later(hass, freezer, 2, 5020) == "off"
    assert _since(hass) == "10:09"
    assert _confidence(hass) == 0


async def test_home_after_one_far_position(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    """A short trip home, of which only the arrival was seen."""
    await _setup_edges(hass, freezer)
    await _home(hass, 1000)
    assert await _later(hass, freezer, 5, 1000) == "off"
    assert _since(hass) == "10:05"
    assert _confidence(hass) == 0


async def test_home_wins_over_a_rule(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    freezer.move_to(START)
    await _home(hass, 0)
    _at(hass, 0)
    _at(hass, 0, BEN)
    await _setup(hass)
    await _set(hass, BEN_BT, "on")
    assert await _set(hass, BEN_ACTIVITY, "in_vehicle") == "off"
    assert hass.states.get(MOVING).attributes["reason"] is None
    assert _confidence(hass) == 0

    # The first position outside shows that it left. The rule knows since when.
    freezer.tick(timedelta(minutes=3))
    _at(hass, 1500, BEN)
    await hass.async_block_till_done()
    assert hass.states.get(MOVING).state == "on"
    assert hass.states.get(MOVING).attributes["reason"] == "rule"
    assert _since(hass) == "10:00"

    # Back home, with the phone still connected, and then not.
    freezer.tick(timedelta(minutes=10))
    _at(hass, 10, BEN)
    await hass.async_block_till_done()
    assert hass.states.get(MOVING).state == "off"
    assert _since(hass) == "10:13"
    freezer.tick(timedelta(minutes=5))
    assert await _set(hass, BEN_BT, "off") == "off"
    assert _since(hass) == "10:13"


async def test_old_far_position_is_not_the_start(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await _setup_edges(hass, freezer)
    assert await _later(hass, freezer, 5, 4000) == "off"
    # Nothing for two hours, and then it drives. The first position was wrong, or another trip.
    assert await _later(hass, freezer, 120, 1000) == "on"
    assert _since(hass) == "12:03"


@pytest.mark.parametrize(("places_after", "state"), [((), "off"), ((5000,), "off"), ((5000, 7000), "on")])
async def test_phone_that_leaves_ends_the_trip_sooner(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory, places_after: tuple[int, ...], state: str
) -> None:
    """Without a moving rule. The tag is silent after it parked, or shows that somebody else drives on."""
    freezer.move_to(START)
    _at(hass, 0)
    _at(hass, 0, BEN)
    hass.states.async_set(BEN_BT, "on")
    await _setup(hass, [{"tracker": TAG}, {"tracker": BEN, "entity": BEN_BT, "state": "on"}])
    for meters in (1000, 1150, 3000):  # 150 m further is also on its way
        freezer.tick(timedelta(minutes=1))
        _at(hass, meters, BEN)
        await hass.async_block_till_done()
    assert await _set(hass, BEN_BT, "off") == "on"
    for meters in places_after:
        await _later(hass, freezer, 1, meters)
    assert await _later(hass, freezer, 3) == state


async def test_two_far_positions_close_together(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await _setup_edges(hass, freezer)
    assert await _later(hass, freezer, 5, 1000) == "off"
    assert await _later(hass, freezer, 1, 1150) == "on"


async def test_position_from_before_the_condition_is_ignored(
    hass: HomeAssistant, freezer: FrozenDateTimeFactory
) -> None:
    """The phone walked far from the car, and connects after it came back."""
    freezer.move_to(START)
    _at(hass, 0)
    hass.states.async_set(BEN_BT, "off")
    await _setup(hass, [{"tracker": TAG}, {"tracker": BEN, "entity": BEN_BT, "state": "on"}])
    freezer.tick(timedelta(minutes=5))
    _at(hass, 1000, BEN)
    await hass.async_block_till_done()
    freezer.tick(timedelta(minutes=5))
    assert await _set(hass, BEN_BT, "on") == "off"
    assert _confidence(hass) == 10
    freezer.tick(timedelta(minutes=1))
    _at(hass, 600, BEN)
    await hass.async_block_till_done()
    assert hass.states.get(MOVING).state == "off"
    assert _confidence(hass) == 50


async def test_home_counts_the_accuracy(hass: HomeAssistant, freezer: FrozenDateTimeFactory) -> None:
    await _setup_edges(hass, freezer)
    await _home(hass, 5000)
    await _later(hass, freezer, 5, 1000)
    assert await _later(hass, freezer, 2, 3000) == "on"
    freezer.tick(timedelta(minutes=2))
    _at(hass, 5120, gps_accuracy=35)  # the radius is 100 m
    await hass.async_block_till_done()
    assert hass.states.get(MOVING).state == "off"
    assert _since(hass) == "10:09"
