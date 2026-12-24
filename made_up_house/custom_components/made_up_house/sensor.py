"""Invented sensors that measure."""

from typing import Any

from homeassistant.components.sensor import SensorEntity, SensorStateClass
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
    add_all(MadeUpSensor, "sensor", entry, async_add_entities)


class MadeUpSensor(MadeUpEntity, SensorEntity):
    """A number."""

    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, house: MadeUpHouse, thing: Any) -> None:
        """Take over the unit."""
        super().__init__(house, thing)
        self._attr_native_unit_of_measurement = thing.unit

    @property
    def native_value(self) -> float:
        """Return what it reports."""
        return self.thing.shown["value"]
