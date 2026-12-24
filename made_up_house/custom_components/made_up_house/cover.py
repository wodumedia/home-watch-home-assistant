"""An invented garage door, gate and shade."""

from typing import Any

from homeassistant.components.cover import CoverEntity, CoverEntityFeature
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
    add_all(MadeUpCover, "cover", entry, async_add_entities)


class MadeUpCover(MadeUpEntity, CoverEntity):
    """Open or closed."""

    _attr_supported_features = CoverEntityFeature.OPEN | CoverEntityFeature.CLOSE

    @property
    def is_closed(self) -> bool:
        """Return what it reports."""
        return self.thing.shown["position"] == "closed"

    @property
    def is_opening(self) -> bool:
        """Return whether it moves."""
        return self.thing.shown["position"] == "opening"

    @property
    def is_closing(self) -> bool:
        """Return whether it moves."""
        return self.thing.shown["position"] == "closing"

    async def async_open_cover(self, **kwargs: Any) -> None:
        """Open it."""
        await self.house.ask(self.thing.key, {"position": "open"})

    async def async_close_cover(self, **kwargs: Any) -> None:
        """Close it."""
        await self.house.ask(self.thing.key, {"position": "closed"})
