"""Pick which tracker of a group a redundant tracker follows. Pure logic, no Home Assistant objects."""

from collections.abc import Callable, Mapping, Sequence, Set
from dataclasses import dataclass
from typing import Any

UNUSABLE_STATES = frozenset({"unknown", "unavailable"})


@dataclass(frozen=True, slots=True)
class Item:
    """A tracker of the group. It is eligible when its condition holds, or when it has none."""

    tracker: str
    entity: str | None = None
    attribute: str | None = None
    state: str | None = None
    moving_entity: str | None = None
    moving_state: str | None = None


@dataclass(frozen=True, slots=True)
class Resolution:
    """The chosen tracker and why. `held` means it is not eligible any more, but its last position stays."""

    source: str | None
    reason: str
    held: bool = False


# Returns the state of an entity, or the value of one of its attributes, as text. None when it is missing.
type ValueOf = Callable[[str, str | None], str | None]


def item_from_mapping(data: Mapping[str, Any]) -> Item:
    """Build an item from its stored form; empty strings mean "not set"."""
    keys = ("entity", "attribute", "state", "moving_entity", "moving_state")
    return Item(data["tracker"], *(data.get(key) or None for key in keys))


def condition_holds(item: Item, value_of: ValueOf) -> bool:
    """The item's condition, like a state condition of an automation. No entity means always."""
    if item.entity is None:
        return True
    value = value_of(item.entity, item.attribute)
    if value is None:
        return False
    return item.state is None or value.casefold() == item.state.casefold()


def resolve(items: Sequence[Item], value_of: ValueOf, seen: Mapping[str, float]) -> Resolution:
    """Among the items that are eligible and whose tracker has data, the tracker that reported last wins.

    `seen` holds, per tracker, when it last reported a new state or position. On a tie the earlier item wins.
    """
    best: tuple[tuple[float, int], int, Item] | None = None
    for number, item in enumerate(items, start=1):
        tracker_state = value_of(item.tracker, None)
        if tracker_state is None or tracker_state in UNUSABLE_STATES or not condition_holds(item, value_of):
            continue
        key = (seen.get(item.tracker, 0.0), -number)
        if best is None or key > best[0]:
            best = (key, number, item)
    if best is None:
        return Resolution(None, "no eligible tracker has data")
    return Resolution(best[2].tracker, f"item {best[1]}: latest report")


def known_match(value_of: ValueOf, entity: str, attribute: str | None, expected: str | None) -> bool | None:
    """Whether the entity has the expected value. None while the entity itself has no data."""
    state = value_of(entity, None)
    if state is None or state in UNUSABLE_STATES:
        return None
    value = value_of(entity, attribute)
    return value is not None and (expected is None or value.casefold() == expected.casefold())


def moving_items(items: Sequence[Item], value_of: ValueOf, moving: Set[Item]) -> frozenset[Item]:
    """The items that say the thing moves. `moving` holds the ones that said so before.

    An item with a condition starts to move when its moving rule is true as well, and moves until the condition ends.
    So a car that waits at a traffic light still moves. Without a condition, the moving rule alone decides.
    An entity without data changes nothing.
    """
    result: set[Item] = set()
    for item in items:
        if item.moving_entity is None:
            continue
        starts = known_match(value_of, item.moving_entity, None, item.moving_state)
        if item.entity is None:
            moves = starts
        else:
            holds = known_match(value_of, item.entity, item.attribute, item.state)
            moves = True if holds and starts else False if holds is False else None
        if moves or (moves is None and item in moving):
            result.add(item)
    return frozenset(result)
