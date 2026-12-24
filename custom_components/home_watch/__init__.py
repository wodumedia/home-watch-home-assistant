"""Home Watch: lets the company that looks after a home see what was ticked."""

import asyncio

from awesomeversion import AwesomeVersion
from homeassistant.const import Platform, __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryError
from homeassistant.helpers import issue_registry as ir

from .const import DOMAIN, ISSUE_NOT_KNOWN, ISSUE_TOO_OLD, MINIMUM_HOME_ASSISTANT
from .house import HomeWatchConfigEntry, House, link_of, outbox_path, take_asked
from .link import LinkError
from .outbox import Outbox

PLATFORMS = [Platform.BINARY_SENSOR]
GOODBYE_TIMEOUT = 10


def is_too_old() -> bool:
    """Tell whether this Home Assistant has a known security hole."""
    return AwesomeVersion(HA_VERSION) < AwesomeVersion(MINIMUM_HOME_ASSISTANT)


async def async_setup_entry(hass: HomeAssistant, entry: HomeWatchConfigEntry) -> bool:
    """Start the connection. Without internet it starts too, and waits."""
    if is_too_old():
        raise ConfigEntryError(
            translation_domain=DOMAIN,
            translation_key="old_home_assistant",
            translation_placeholders={"minimum": MINIMUM_HOME_ASSISTANT},
        )
    entry.runtime_data = House(hass, entry)
    await entry.runtime_data.async_start()
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HomeWatchConfigEntry) -> bool:
    """Stop the connection."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: HomeWatchConfigEntry) -> None:
    """Say goodbye and leave nothing behind."""
    reason = "asked" if take_asked(hass, entry) else "removed"
    try:
        async with asyncio.timeout(GOODBYE_TIMEOUT):
            await link_of(hass, entry.data).call("end", {"reason": reason})
    except LinkError, TimeoutError:
        # The app hears nothing and sees a silent house. The office ends it there.
        pass
    outbox = Outbox(outbox_path(hass, entry.entry_id))
    await hass.async_add_executor_job(outbox.delete)
    for issue in (ISSUE_NOT_KNOWN, ISSUE_TOO_OLD):
        ir.async_delete_issue(hass, DOMAIN, issue)
