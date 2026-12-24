"""A house that does not exist, to test the Home Watch add-on with."""

from homeassistant.config_entries import SOURCE_IMPORT, ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import (
    HomeAssistant,
    ServiceCall,
    ServiceResponse,
    SupportsResponse,
)
from homeassistant.exceptions import ServiceValidationError
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType
import probatio as vol

from .things import MadeUpHouse

DOMAIN = "made_up_house"
CONFIG_SCHEMA = cv.empty_config_schema(DOMAIN)
PLATFORMS = [
    Platform.ALARM_CONTROL_PANEL,
    Platform.BINARY_SENSOR,
    Platform.CAMERA,
    Platform.CLIMATE,
    Platform.COVER,
    Platform.LIGHT,
    Platform.LOCK,
    Platform.SENSOR,
    Platform.SWITCH,
    Platform.VALVE,
]

type MadeUpEntry = ConfigEntry[MadeUpHouse]

FAULTS = {
    "silent": "silent",
    "stuck": "stuck",
    "slow": "slow",
    "refuse": "refusing",
    "guess": "guessing",
    "back": None,
}
HAPPENINGS = {
    "leak": {"on": True},
    "dry": {"on": False},
    "on": {"on": True},
    "off": {"on": False},
    "open": {"position": "open"},
    "close": {"position": "closed"},
}


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Offer the two actions by which the house is played with."""
    if not hass.config_entries.async_entries(DOMAIN):
        hass.async_create_task(
            hass.config_entries.flow.async_init(
                DOMAIN, context={"source": SOURCE_IMPORT}, data={}
            )
        )

    def house() -> MadeUpHouse:
        return hass.config_entries.async_loaded_entries(DOMAIN)[0].runtime_data

    async def do(call: ServiceCall) -> None:
        what, key, change = call.data["what"], call.data["thing"], call.data["change"]
        if key not in house().things:
            raise ServiceValidationError(f"There is no {key} in this house")
        if key == "water" and what in ("by_itself", "by_hand"):
            house().valve_closes_itself = what == "by_itself"
        elif what in FAULTS:
            house().fail(key, FAULTS[what])
        elif what == "lie":
            house().lie(key, change)
        elif what in HAPPENINGS or what == "set":
            house().happen(key, {**HAPPENINGS.get(what, {}), **change})
        else:
            raise ServiceValidationError(f"Nothing here can {what}")

    async def look(call: ServiceCall) -> ServiceResponse:
        return house().look()

    hass.services.async_register(
        DOMAIN,
        "do",
        do,
        vol.Schema(
            {
                vol.Required("what"): str,
                vol.Required("thing"): str,
                vol.Optional("change", default={}): dict,
            }
        ),
    )
    hass.services.async_register(
        DOMAIN, "look", look, supports_response=SupportsResponse.ONLY
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: MadeUpEntry) -> bool:
    """Build the house."""
    entry.runtime_data = MadeUpHouse(hass)
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: MadeUpEntry) -> bool:
    """Take the house down."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
