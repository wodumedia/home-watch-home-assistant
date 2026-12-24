"""Invented thermostats."""

from typing import Any

from homeassistant.components.climate import (
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import UnitOfTemperature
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
    add_all(MadeUpThermostat, "climate", entry, async_add_entities)


class MadeUpThermostat(MadeUpEntity, ClimateEntity):
    """Heats and cools air that is not there."""

    _attr_hvac_modes = [  # noqa: RUF012
        HVACMode.OFF,
        HVACMode.HEAT,
        HVACMode.COOL,
        HVACMode.HEAT_COOL,
    ]
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.TARGET_TEMPERATURE_RANGE
    )
    _attr_native_temperature_unit = UnitOfTemperature.FAHRENHEIT

    @property
    def hvac_mode(self) -> HVACMode:
        """Return what it reports."""
        return HVACMode(self.thing.shown["mode"])

    @property
    def hvac_action(self) -> HVACAction:
        """Return what it is doing."""
        off = self.hvac_mode is HVACMode.OFF
        return HVACAction.OFF if off else HVACAction.IDLE

    @property
    def native_current_temperature(self) -> float | None:
        """Return what it measures."""
        return self.thing.shown["current"]

    @property
    def current_humidity(self) -> float | None:
        """Return what it measures."""
        return self.thing.shown["humidity"]

    @property
    def native_target_temperature(self) -> float | None:
        """Return what it is set to."""
        return self.thing.shown["target"]

    @property
    def native_target_temperature_low(self) -> float | None:
        """Return the lower end, when it has two."""
        return self.thing.shown["low"]

    @property
    def native_target_temperature_high(self) -> float | None:
        """Return the upper end, when it has two."""
        return self.thing.shown["high"]

    async def async_set_temperature(self, **kwargs: Any) -> None:
        """Set it."""
        names = {
            "temperature": "target",
            "target_temp_low": "low",
            "target_temp_high": "high",
        }
        await self.house.ask(
            self.thing.key,
            {names[key]: value for key, value in kwargs.items() if key in names},
        )

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        """Change the mode."""
        await self.house.ask(self.thing.key, {"mode": hvac_mode.value})
