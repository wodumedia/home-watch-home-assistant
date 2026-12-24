"""An invented lock. The app may never see it."""

from typing import Any

from homeassistant.components.lock import LockEntity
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
    add_all(MadeUpLock, "lock", entry, async_add_entities)


class MadeUpLock(MadeUpEntity, LockEntity):
    """Locked or not."""

    @property
    def is_locked(self) -> bool:
        """Return what it reports."""
        return self.thing.shown["locked"]

    async def async_lock(self, **kwargs: Any) -> None:
        """Lock it."""
        await self.house.ask(self.thing.key, {"locked": True})

    async def async_unlock(self, **kwargs: Any) -> None:
        """Unlock it."""
        await self.house.ask(self.thing.key, {"locked": False})
