"""Constants for the Redundant Device Tracker integration."""

DOMAIN = "redundant_device_tracker"

CONF_ITEMS = "items"
CONF_TRACKER = "tracker"
CONF_ENTITY = "entity"
CONF_ATTRIBUTE = "attribute"
CONF_STATE = "state"
CONF_ITEM = "item"
CONF_REMOVE = "remove"
CONF_PICTURE = "picture"

ATTR_ACTIVE_SOURCE = "active_source"
ATTR_REASON = "reason"
ATTR_SOURCES = "sources"

SIGNAL_UPDATED = f"{DOMAIN}_updated_" + "{}"
SIGNAL_RESYNC = f"{DOMAIN}_resync_" + "{}"
