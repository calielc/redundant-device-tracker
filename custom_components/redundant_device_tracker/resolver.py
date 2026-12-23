"""Pick which tracker of a group a redundant tracker follows. Pure logic, no Home Assistant objects."""

from collections.abc import Callable, Mapping, Sequence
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


@dataclass(frozen=True, slots=True)
class Resolution:
    """The chosen tracker and why."""

    source: str | None
    reason: str


# Returns the state of an entity, or the value of one of its attributes, as text. None when it is missing.
type ValueOf = Callable[[str, str | None], str | None]


def item_from_mapping(data: Mapping[str, Any]) -> Item:
    """Build an item from its stored form; empty strings mean "not set"."""
    return Item(data["tracker"], data.get("entity") or None, data.get("attribute") or None, data.get("state") or None)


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
