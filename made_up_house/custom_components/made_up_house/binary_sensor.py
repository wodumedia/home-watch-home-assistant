"""Invented sensors that know two states."""

from homeassistant.components.binary_sensor import BinarySensorEntity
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
    add_all(MadeUpBinarySensor, "binary_sensor", entry, async_add_entities)


class MadeUpBinarySensor(MadeUpEntity, BinarySensorEntity):
    """Wet or dry, on or off."""

    @property
    def is_on(self) -> bool:
        """Return what it reports."""
        return self.thing.shown["on"]
