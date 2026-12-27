"""Config flow: one entry per redundant tracker. The options list its items."""

import re
from typing import Any

import probatio
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.const import ATTR_FRIENDLY_NAME, CONF_NAME
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    MediaSelector,
    MediaSelectorConfig,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)

from .const import (
    CONF_ATTRIBUTE,
    CONF_ENTITY,
    CONF_GRAY_AREA,
    CONF_ITEM,
    CONF_ITEMS,
    CONF_MOVING_ABOVE,
    CONF_MOVING_ENTITY,
    CONF_MOVING_STATE,
    CONF_PICTURE,
    CONF_PICTURE_UPLOAD,
    CONF_RANGE,
    CONF_REMOVE,
    CONF_SILENCE,
    CONF_SPEED,
    CONF_STATE,
    CONF_STOP,
    CONF_STOPPED_BELOW,
    CONF_THRESHOLDS,
    CONF_TRACKER,
    CONF_TYPE,
    DOMAIN,
)
from .motion import OTHER, PROFILES
from .profile import default_thresholds, thresholds_of

# Of each threshold: the lowest and highest value, the step and the unit.
THRESHOLDS = {
    CONF_RANGE: (50, 1000, 10, "m"),
    CONF_STOP: (1, 30, 1, "min"),
    CONF_SILENCE: (5, 120, 1, "min"),
    CONF_SPEED: (1, 130, 1, "km/h"),
}
# Both edges are on the same scale: from surely stopped to surely moving.
GRAY_AREA = {CONF_STOPPED_BELOW: (0, 100, 5, "%"), CONF_MOVING_ABOVE: (0, 100, 5, "%")}

TRACKER_DOMAINS = ["device_tracker", "person"]

UPLOAD_PREFIX = "media-source://image_upload/"
UPLOAD_URL = re.compile(r"/api/image/serve/([0-9a-f]+)/")


def _entity_label(hass: HomeAssistant, entity_id: str, *, markdown: bool) -> str:
    """The friendly name of an entity with its ID, or only the ID when the entity has no name."""
    state = hass.states.get(entity_id)
    name = state.attributes.get(ATTR_FRIENDLY_NAME) if state else None
    if markdown:
        return f"{name} `{entity_id}`" if name else f"`{entity_id}`"
    return f"{name} [{entity_id}]" if name else entity_id


def _item_label(hass: HomeAssistant, number: int, item: dict[str, str], *, markdown: bool) -> str:
    """One line for the item: its tracker and, when it has one, its condition."""
    label = f"{number}. {_entity_label(hass, item[CONF_TRACKER], markdown=markdown)}"
    if entity := item.get(CONF_ENTITY):
        subject = _entity_label(hass, entity, markdown=markdown)
        if attribute := item.get(CONF_ATTRIBUTE):
            subject += f" attribute {attribute}"
        label += f" when {subject} is {item.get(CONF_STATE, '')}"
    if entity := item.get(CONF_MOVING_ENTITY):
        subject = _entity_label(hass, entity, markdown=markdown)
        label += f", moving when {subject} is {item.get(CONF_MOVING_STATE, '')}"
    return label


def _item_schema(
    defaults: dict[str, Any] | None = None, *, exclude: list[str], with_remove: bool = False
) -> probatio.Schema:
    values = defaults or {}
    fields: dict[Any, Any] = {
        probatio.Required(CONF_TRACKER, default=values.get(CONF_TRACKER, probatio.UNDEFINED)): EntitySelector(
            EntitySelectorConfig(domain=TRACKER_DOMAINS, exclude_entities=exclude)
        ),
        probatio.Optional(CONF_ENTITY, description={"suggested_value": values.get(CONF_ENTITY)}): EntitySelector(
            EntitySelectorConfig()
        ),
        probatio.Optional(CONF_ATTRIBUTE, description={"suggested_value": values.get(CONF_ATTRIBUTE)}): TextSelector(
            TextSelectorConfig()
        ),
        probatio.Optional(CONF_STATE, description={"suggested_value": values.get(CONF_STATE)}): TextSelector(
            TextSelectorConfig()
        ),
        probatio.Optional(
            CONF_MOVING_ENTITY, description={"suggested_value": values.get(CONF_MOVING_ENTITY)}
        ): EntitySelector(EntitySelectorConfig(exclude_entities=exclude)),
        probatio.Optional(
            CONF_MOVING_STATE, description={"suggested_value": values.get(CONF_MOVING_STATE)}
        ): TextSelector(TextSelectorConfig()),
    }
    if with_remove:
        fields[probatio.Optional(CONF_REMOVE, default=False)] = BooleanSelector()
    return probatio.Schema(fields)


def _check_item(user_input: dict[str, Any]) -> dict[str, str]:
    """A condition and a moving rule each need an entity and a state to compare with."""
    errors: dict[str, str] = {}
    if user_input.get(CONF_ENTITY):
        if not user_input.get(CONF_STATE):
            errors[CONF_STATE] = "state_required"
    elif user_input.get(CONF_ATTRIBUTE) or user_input.get(CONF_STATE):
        errors[CONF_ENTITY] = "entity_required"
    if user_input.get(CONF_MOVING_ENTITY) and not user_input.get(CONF_MOVING_STATE):
        errors[CONF_MOVING_STATE] = "state_required"
    elif user_input.get(CONF_MOVING_STATE) and not user_input.get(CONF_MOVING_ENTITY):
        errors[CONF_MOVING_ENTITY] = "entity_required"
    return errors


def _type_field(current: str = OTHER) -> dict[Any, Any]:
    """What the thing is. It decides how its positions are read."""
    return {
        probatio.Required(CONF_TYPE, default=current): SelectSelector(
            SelectSelectorConfig(options=list(PROFILES), mode=SelectSelectorMode.DROPDOWN, translation_key=CONF_TYPE)
        )
    }


def _threshold_fields(values: dict[str, float]) -> dict[Any, Any]:
    """A slider for each threshold. The two edges of the gray area are together in a section."""
    return {
        **_sliders(THRESHOLDS, values),
        probatio.Required(CONF_GRAY_AREA): section(probatio.Schema(_sliders(GRAY_AREA, values))),
    }


def _gray_area_bar(values: dict[str, float]) -> str:
    """Draw the scale from 0% to 100%, with the gray area in it. One character is 5%."""
    low, high = (round(values[key] / 5) for key in (CONF_STOPPED_BELOW, CONF_MOVING_ABOVE))
    return "█" * low + "░" * (high - low) + "█" * (20 - high)


def _sliders(ranges: dict[str, tuple[float, float, float, str]], values: dict[str, float]) -> dict[Any, Any]:
    return {
        probatio.Required(key, default=values[key]): NumberSelector(
            NumberSelectorConfig(min=low, max=high, step=step, unit_of_measurement=unit, mode=NumberSelectorMode.SLIDER)
        )
        for key, (low, high, step, unit) in ranges.items()
    }


def _picture_fields() -> dict[Any, Any]:
    """A picture is an uploaded image, or a path or web address."""
    return {
        probatio.Optional(CONF_PICTURE_UPLOAD): MediaSelector(
            MediaSelectorConfig(accept=["image/*"], image_upload=True)
        ),
        probatio.Optional(CONF_PICTURE): TextSelector(TextSelectorConfig()),
    }


def _picture_values(picture: str | None) -> dict[str, Any]:
    """Put the stored picture in the field it came from."""
    if not picture:
        return {}
    if match := UPLOAD_URL.match(picture):
        return {
            CONF_PICTURE_UPLOAD: {
                "media_content_id": f"{UPLOAD_PREFIX}{match[1]}",
                "media_content_type": "image/png",
                "metadata": {},
            }
        }
    return {CONF_PICTURE: picture}


def _read_picture(user_input: dict[str, Any], current: str | None = None) -> tuple[str | None, dict[str, str]]:
    """The picture to store, and the errors. With both fields filled in, the one that is new wins."""
    path = user_input.get(CONF_PICTURE)
    if path and not path.startswith(("/", "https://", "http://")):
        return None, {CONF_PICTURE: "invalid_picture"}
    uploaded = None
    if media := user_input.get(CONF_PICTURE_UPLOAD):
        media_id = media["media_content_id"]
        # Only uploaded images have an address that keeps working. The others get one that expires.
        if not media_id.startswith(UPLOAD_PREFIX):
            return None, {CONF_PICTURE_UPLOAD: "not_uploaded"}
        uploaded = f"/api/image/serve/{media_id.removeprefix(UPLOAD_PREFIX)}/512x512"
    pictures = [picture for picture in (uploaded, path) if picture]
    return next((picture for picture in pictures if picture != current), pictures[0] if pictures else None), {}


def _clean(user_input: dict[str, Any]) -> dict[str, str]:
    return {key: value for key, value in user_input.items() if value}


class RedundantDeviceTrackerOptionsFlow(OptionsFlowWithReload):
    """Single-purpose steps: a menu that lists the items, add an item, and change or remove one."""

    def __init__(self) -> None:
        """Remember which item is being changed."""
        self._index = 0

    def _items(self) -> list[dict[str, str]]:
        return list(self.config_entry.options.get(CONF_ITEMS, []))

    def _own_entities(self) -> list[str]:
        """The entities of this entry. Its tracker must not follow itself."""
        registry = er.async_get(self.hass)
        return [e.entity_id for e in er.async_entries_for_config_entry(registry, self.config_entry.entry_id)]

    def _save(self, items: list[dict[str, str]]) -> ConfigFlowResult:
        return self.async_create_entry(data={**self.config_entry.options, CONF_ITEMS: items})

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """List the items and offer what can be done with them."""
        items = self._items()
        menu = ["add_item", *(["pick_item"] if items else []), "type", "thresholds", "picture"]
        summary = "\n".join(_item_label(self.hass, number, item, markdown=True) for number, item in enumerate(items, 1))
        return self.async_show_menu(
            step_id="init",
            menu_options=menu,
            description_placeholders={"items": summary or "The group has no items yet."},
        )

    async def async_step_add_item(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Add a tracker, with an optional condition."""
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _check_item(user_input)
            if not errors:
                return self._save([*self._items(), _clean(user_input)])
        return self.async_show_form(
            step_id="add_item", data_schema=_item_schema(user_input, exclude=self._own_entities()), errors=errors
        )

    async def async_step_type(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Change what the thing is. Another type starts with its own thresholds."""
        current = self.config_entry.options.get(CONF_TYPE, OTHER)
        if user_input is not None:
            options = {**self.config_entry.options, **user_input}
            if user_input[CONF_TYPE] != current:
                options.pop(CONF_THRESHOLDS, None)
            return self.async_create_entry(data=options)
        return self.async_show_form(step_id="type", data_schema=probatio.Schema(_type_field(current)))

    async def async_step_thresholds(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Move the thresholds up or down. Only those that differ from the type are stored."""
        options = dict(self.config_entry.options)
        defaults = default_thresholds(options.get(CONF_TYPE, OTHER))
        saved = values = thresholds_of(options)
        errors: dict[str, str] = {}
        if user_input is not None:
            values = {**user_input, **user_input[CONF_GRAY_AREA]}
            del values[CONF_GRAY_AREA]
            if values[CONF_STOPPED_BELOW] > values[CONF_MOVING_ABOVE]:
                errors["base"] = "edges_crossed"
            else:
                changed = {key: value for key, value in values.items() if value != defaults[key]}
                options.pop(CONF_THRESHOLDS, None)
                if changed:
                    options[CONF_THRESHOLDS] = changed
                return self.async_create_entry(data=options)
        return self.async_show_form(
            step_id="thresholds",
            data_schema=probatio.Schema(_threshold_fields(values)),
            description_placeholders={
                **{key: f"{value:g}" for key, value in defaults.items()},
                "bar": _gray_area_bar(saved),
                "low": f"{saved[CONF_STOPPED_BELOW]:g}",
                "high": f"{saved[CONF_MOVING_ABOVE]:g}",
            },
            errors=errors,
        )

    async def async_step_picture(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Set the picture, or clear it to use the one of the trackers."""
        errors: dict[str, str] = {}
        current = self.config_entry.options.get(CONF_PICTURE)
        if user_input is not None:
            picture, errors = _read_picture(user_input, current)
            if not errors:
                options = {key: value for key, value in self.config_entry.options.items() if key != CONF_PICTURE}
                if picture:
                    options[CONF_PICTURE] = picture
                return self.async_create_entry(data=options)
        values = _picture_values(current) if user_input is None else user_input
        return self.async_show_form(
            step_id="picture",
            data_schema=self.add_suggested_values_to_schema(probatio.Schema(_picture_fields()), values),
            errors=errors,
        )

    async def async_step_pick_item(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick the item to change or remove."""
        if user_input is not None:
            self._index = int(user_input[CONF_ITEM]) - 1
            return await self.async_step_edit_item()
        options = [
            {"value": str(number), "label": _item_label(self.hass, number, item, markdown=False)}
            for number, item in enumerate(self._items(), 1)
        ]
        schema = probatio.Schema(
            {
                probatio.Required(CONF_ITEM): SelectSelector(
                    SelectSelectorConfig(options=options, mode=SelectSelectorMode.LIST)
                )
            }
        )
        return self.async_show_form(step_id="pick_item", data_schema=schema)

    async def async_step_edit_item(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Change the picked item, or remove it."""
        items = self._items()
        errors: dict[str, str] = {}
        if user_input is not None:
            if user_input.get(CONF_REMOVE):
                del items[self._index]
                return self._save(items)
            errors = _check_item(user_input)
            if not errors:
                items[self._index] = _clean({key: value for key, value in user_input.items() if key != CONF_REMOVE})
                return self._save(items)
        return self.async_show_form(
            step_id="edit_item",
            data_schema=_item_schema(user_input or items[self._index], exclude=self._own_entities(), with_remove=True),
            errors=errors,
        )


class RedundantDeviceTrackerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Create a redundant device tracker: a name and its first tracker."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlowWithReload:
        """Return the options flow."""
        return RedundantDeviceTrackerOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the name and the first tracker. More items are added under Configure."""
        errors: dict[str, str] = {}
        if user_input is not None:
            picture, errors = _read_picture(user_input)
            if not errors:
                options: dict[str, Any] = {
                    CONF_ITEMS: [{CONF_TRACKER: user_input[CONF_TRACKER]}],
                    CONF_TYPE: user_input[CONF_TYPE],
                }
                if picture:
                    options[CONF_PICTURE] = picture
                return self.async_create_entry(title=user_input[CONF_NAME], data={}, options=options)
        schema = probatio.Schema(
            {
                probatio.Required(CONF_NAME): TextSelector(TextSelectorConfig()),
                **_type_field(),
                probatio.Required(CONF_TRACKER): EntitySelector(EntitySelectorConfig(domain=TRACKER_DOMAINS)),
                **_picture_fields(),
            }
        )
        return self.async_show_form(
            step_id="user", data_schema=self.add_suggested_values_to_schema(schema, user_input), errors=errors
        )
