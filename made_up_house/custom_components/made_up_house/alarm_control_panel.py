"""An invented alarm. The app may never see it."""

from homeassistant.components.alarm_control_panel import (
    AlarmControlPanelEntity,
    AlarmControlPanelState,
)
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
    add_all(MadeUpAlarm, "alarm_control_panel", entry, async_add_entities)


class MadeUpAlarm(MadeUpEntity, AlarmControlPanelEntity):
    """Armed or not."""

    _attr_code_arm_required = False

    @property
    def alarm_state(self) -> AlarmControlPanelState:
        """Return what it reports."""
        if self.thing.shown["armed"]:
            return AlarmControlPanelState.ARMED_AWAY
        return AlarmControlPanelState.DISARMED

    async def async_alarm_disarm(self, code: str | None = None) -> None:
        """Switch it off."""
        await self.house.ask(self.thing.key, {"armed": False})
