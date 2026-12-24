"""Numbers for finding a fault. No names, keys, codes or readings."""

from collections import Counter
from typing import Any

from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant

from .const import ADDON_VERSION, CONF_SEE, CONF_SWITCH
from .house import HomeWatchConfigEntry


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: HomeWatchConfigEntry
) -> dict[str, Any]:
    """Return what can be shown to anybody."""
    see = entry.options.get(CONF_SEE, {})
    house = entry.runtime_data
    waiting, oldest = await hass.async_add_executor_job(house.outbox.waiting)
    return {
        "addon": ADDON_VERSION,
        "home_assistant": HA_VERSION,
        "connected": house.connected,
        "may_see": dict(Counter(see.values())),
        "may_switch": dict(
            Counter(
                see[key] for key in entry.options.get(CONF_SWITCH, []) if key in see
            )
        ),
        "events_waiting": waiting,
        "oldest_waiting": oldest,
        "events_lost": await hass.async_add_executor_job(house.outbox.lost),
        "clock_known": house.link.clock is not None,
    }
