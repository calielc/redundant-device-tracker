"""The numbers of an entry: those of its type, with the thresholds that the user changed."""

from collections.abc import Mapping
from typing import Any

from .const import (
    CONF_MOVING_ABOVE,
    CONF_RANGE,
    CONF_SILENCE,
    CONF_SPEED,
    CONF_STOP,
    CONF_STOPPED_BELOW,
    CONF_THRESHOLDS,
    CONF_TYPE,
)
from .motion import OTHER, PROFILES, Profile


def default_thresholds(kind: str) -> dict[str, float]:
    """The thresholds of a type, in the units of the settings."""
    profile = PROFILES[kind]
    return {
        CONF_RANGE: profile.same_place_meters,
        CONF_STOP: profile.stop_seconds / 60,
        CONF_SILENCE: profile.silence_seconds / 60,
        CONF_SPEED: profile.kilometers_per_hour,
        CONF_STOPPED_BELOW: profile.stopped_below,
        CONF_MOVING_ABOVE: profile.moving_above,
    }


def thresholds_of(options: Mapping[str, Any]) -> dict[str, float]:
    """The thresholds of an entry."""
    return {**default_thresholds(options.get(CONF_TYPE, OTHER)), **options.get(CONF_THRESHOLDS, {})}


def profile_of(options: Mapping[str, Any]) -> Profile:
    """How the thing of an entry moves."""
    values = thresholds_of(options)
    return Profile(
        same_place_meters=values[CONF_RANGE],
        stop_seconds=values[CONF_STOP] * 60,
        silence_seconds=values[CONF_SILENCE] * 60,
        kilometers_per_hour=values[CONF_SPEED],
        stopped_below=values[CONF_STOPPED_BELOW],
        moving_above=values[CONF_MOVING_ABOVE],
        icon=PROFILES[options.get(CONF_TYPE, OTHER)].icon,
    )
