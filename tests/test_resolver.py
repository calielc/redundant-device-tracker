"""Which tracker of the group is followed, with today's car and phones as the scenario."""

from custom_components.redundant_device_tracker.resolver import Item, moving_items, resolve

TAG = "device_tracker.car_tag"
ANNA = "device_tracker.anna_phone"
BEN = "device_tracker.ben_phone"
ANNA_BT = "binary_sensor.anna_connected_car"
BEN_BT = "binary_sensor.ben_connected_car"
ITEMS = [Item(TAG), Item(ANNA, ANNA_BT, None, "on"), Item(BEN, BEN_BT, None, "on")]


def _lookup(values: dict[tuple[str, str | None], str]):
    return lambda entity, attribute: values.get((entity, attribute))


BASE = {
    (TAG, None): "home",
    (ANNA, None): "home",
    (BEN, None): "home",
    (ANNA_BT, None): "off",
    (BEN_BT, None): "off",
}


def test_item_without_condition_is_always_eligible() -> None:
    assert resolve(ITEMS, _lookup(BASE), {}).source == TAG


def test_latest_report_wins_among_eligible() -> None:
    values = {**BASE, (ANNA_BT, None): "on", (BEN_BT, None): "on"}
    seen = {TAG: 100.0, ANNA: 200.0, BEN: 300.0}
    assert resolve(ITEMS, _lookup(values), seen).source == BEN
    seen[ANNA] = 400.0
    assert resolve(ITEMS, _lookup(values), seen).source == ANNA


def test_ineligible_tracker_never_wins() -> None:
    seen = {TAG: 100.0, ANNA: 900.0, BEN: 900.0}  # both phones reported later, but are not connected
    assert resolve(ITEMS, _lookup(BASE), seen).source == TAG


def test_tie_goes_to_the_earlier_item() -> None:
    values = {**BASE, (ANNA_BT, None): "on"}
    assert resolve(ITEMS, _lookup(values), {TAG: 5.0, ANNA: 5.0}).source == TAG


def test_tracker_without_data_is_skipped() -> None:
    values = {**BASE, (TAG, None): "unavailable"}
    assert resolve(ITEMS, _lookup(values), {}).source is None
    values[(ANNA_BT, None)] = "on"
    assert resolve(ITEMS, _lookup(values), {}).source == ANNA


def test_condition_on_an_attribute() -> None:
    items = [Item(TAG), Item(ANNA, "sensor.phone", "connected_to", "Car")]
    values = {(TAG, None): "home", (ANNA, None): "home", ("sensor.phone", "connected_to"): "car"}
    assert resolve(items, _lookup(values), {TAG: 1.0, ANNA: 2.0}).source == ANNA
    values[("sensor.phone", "connected_to")] = "house"
    assert resolve(items, _lookup(values), {TAG: 1.0, ANNA: 2.0}).source == TAG
    del values[("sensor.phone", "connected_to")]
    assert resolve(items, _lookup(values), {TAG: 1.0, ANNA: 2.0}).source == TAG


def test_nothing_reports() -> None:
    assert resolve(ITEMS, _lookup({}), {}).source is None


def test_moving_rule_without_condition_follows_the_rule() -> None:
    item = Item(TAG, moving_entity="sensor.speed", moving_state="driving")
    values = {("sensor.speed", None): "Driving"}
    assert moving_items([item], _lookup(values), frozenset()) == {item}
    values[("sensor.speed", None)] = "unavailable"
    assert moving_items([item], _lookup(values), {item}) == {item}
    values[("sensor.speed", None)] = "still"
    assert moving_items([item], _lookup(values), {item}) == frozenset()


def test_missing_attribute_ends_the_movement() -> None:
    item = Item(ANNA, "sensor.phone", "connected_to", "Car", "sensor.activity", "in_vehicle")
    values = {("sensor.phone", None): "1", ("sensor.phone", "connected_to"): "Car"}
    assert moving_items([item], _lookup(values), {item}) == {item}
    del values[("sensor.phone", "connected_to")]
    assert moving_items([item], _lookup(values), {item}) == frozenset()
