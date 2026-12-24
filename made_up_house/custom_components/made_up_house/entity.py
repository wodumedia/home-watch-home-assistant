"""What all invented devices have in common."""

from homeassistant.config_entries import ConfigEntry
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .things import MadeUpHouse, Thing


class MadeUpEntity(Entity):
    """One thing, as Home Assistant sees it."""

    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, house: MadeUpHouse, thing: Thing) -> None:
        """Take over the description."""
        super().__init__()
        self.house = house
        self.thing = thing
        self._attr_unique_id = thing.key
        self._attr_name = thing.name
        self._attr_device_class = thing.device_class
        self._attr_device_info = DeviceInfo(
            identifiers={("made_up_house", thing.device)},
            name=thing.device,
            manufacturer=thing.maker,
            model="Made-up",
            suggested_area=thing.room,
        )

    @property
    def available(self) -> bool:
        """Return whether it answers."""
        return self.thing.answers

    @property
    def assumed_state(self) -> bool:
        """Return whether Home Assistant only guesses."""
        return self.thing.fault == "guessing"

    async def async_added_to_hass(self) -> None:
        """Report changes from now on."""
        self.thing.tell = self.async_write_ha_state

    async def async_will_remove_from_hass(self) -> None:
        """Stop reporting."""
        self.thing.tell = None


def add_all(
    entity: type[MadeUpEntity],
    platform: str,
    entry: ConfigEntry[MadeUpHouse],
    add: AddConfigEntryEntitiesCallback,
) -> None:
    """Add everything of one kind."""
    house = entry.runtime_data
    add(entity(house, t) for t in house.things.values() if t.platform == platform)
