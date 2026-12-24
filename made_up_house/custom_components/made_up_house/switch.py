"""An invented relay. Nobody knows what hangs on it."""

from typing import Any

from homeassistant.components.switch import SwitchEntity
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
    add_all(MadeUpSwitch, "switch", entry, async_add_entities)


class MadeUpSwitch(MadeUpEntity, SwitchEntity):
    """On or off."""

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
