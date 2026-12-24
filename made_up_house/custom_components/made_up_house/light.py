"""Invented lights."""

from typing import Any

from homeassistant.components.light import ColorMode, LightEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .entity import MadeUpEntity, add_all
from .things import MadeUpHouse


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry[MadeUpHouse],
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add them."""
    add_all(MadeUpLight, "light", entry, async_add_entities)


class MadeUpLight(MadeUpEntity, LightEntity):
    """On or off."""

    _attr_color_mode = ColorMode.ONOFF
    _attr_supported_color_modes = {ColorMode.ONOFF}  # noqa: RUF012

    @property
    def is_on(self) -> bool:
        """Return what it reports."""
        return self.thing.shown["on"]

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Switch it on."""
        await self.house.ask(self.thing.key, {"on": True})

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Switch it off."""
        await self.house.ask(self.thing.key, {"on": False})
