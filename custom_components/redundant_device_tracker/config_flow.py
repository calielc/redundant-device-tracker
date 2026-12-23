"""Config flow: one entry per redundant tracker. The options list its items."""

from typing import Any

import probatio
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlowWithReload
from homeassistant.const import CONF_NAME
from homeassistant.core import callback
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
)

from .const import (
    CONF_ATTRIBUTE,
    CONF_ENTITY,
    CONF_ITEM,
    CONF_ITEMS,
    CONF_REMOVE,
    CONF_STATE,
    CONF_TRACKER,
    DOMAIN,
)

TRACKER_DOMAINS = ["device_tracker", "person"]


def _item_label(number: int, item: dict[str, str]) -> str:
    """One line for the item: its tracker and, when it has one, its condition."""
    label = f"{number}. {item[CONF_TRACKER]}"
    if entity := item.get(CONF_ENTITY):
        subject = f"{entity} attribute {item[CONF_ATTRIBUTE]}" if item.get(CONF_ATTRIBUTE) else entity
        label += f" when {subject} is {item.get(CONF_STATE, '')}"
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
    }
    if with_remove:
        fields[probatio.Optional(CONF_REMOVE, default=False)] = BooleanSelector()
    return probatio.Schema(fields)


def _check_item(user_input: dict[str, Any]) -> dict[str, str]:
    """A condition needs an entity and a state to compare with."""
    errors: dict[str, str] = {}
    if user_input.get(CONF_ENTITY):
        if not user_input.get(CONF_STATE):
            errors[CONF_STATE] = "state_required"
    elif user_input.get(CONF_ATTRIBUTE) or user_input.get(CONF_STATE):
        errors[CONF_ENTITY] = "entity_required"
    return errors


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
        return self.async_create_entry(data={CONF_ITEMS: items})

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """List the items and offer what can be done with them."""
        items = self._items()
        menu = ["add_item", "pick_item"] if items else ["add_item"]
        summary = "\n".join(_item_label(number, item) for number, item in enumerate(items, 1))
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

    async def async_step_pick_item(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick the item to change or remove."""
        if user_input is not None:
            self._index = int(user_input[CONF_ITEM]) - 1
            return await self.async_step_edit_item()
        options = [
            {"value": str(number), "label": _item_label(number, item)} for number, item in enumerate(self._items(), 1)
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
        if user_input is not None:
            return self.async_create_entry(
                title=user_input[CONF_NAME],
                data={},
                options={CONF_ITEMS: [{CONF_TRACKER: user_input[CONF_TRACKER]}]},
            )
        schema = probatio.Schema(
            {
                probatio.Required(CONF_NAME): TextSelector(TextSelectorConfig()),
                probatio.Required(CONF_TRACKER): EntitySelector(EntitySelectorConfig(domain=TRACKER_DOMAINS)),
            }
        )
        return self.async_show_form(step_id="user", data_schema=schema)
