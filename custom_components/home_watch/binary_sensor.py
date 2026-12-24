"""Shows in Home Assistant whether the app can be reached."""

from homeassistant.components.binary_sensor import (
    BinarySensorDeviceClass,
    BinarySensorEntity,
)
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import ADDON_VERSION, CONF_COMPANY, DOMAIN
from .house import HomeWatchConfigEntry

PARALLEL_UPDATES = 0


async def async_setup_entry(
    hass: HomeAssistant,
    entry: HomeWatchConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the one entity."""
    async_add_entities([ConnectionSensor(entry)])


class ConnectionSensor(BinarySensorEntity):
    """On while the app answers."""

    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_has_entity_name = True
    _attr_should_poll = False

    def __init__(self, entry: HomeWatchConfigEntry) -> None:
        """Remember the connection."""
        self._house = entry.runtime_data
        self._attr_unique_id = f"{entry.entry_id}_connection"
        self._attr_device_info = DeviceInfo(
            entry_type=DeviceEntryType.SERVICE,
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer=entry.data[CONF_COMPANY],
            model="Home Watch",
            sw_version=ADDON_VERSION,
        )

    @property
    def is_on(self) -> bool:
        """Return whether the last call went well."""
        return self._house.connected

    async def async_added_to_hass(self) -> None:
        """Follow the connection."""
        self.async_on_remove(self._house.listen(self.async_write_ha_state))
