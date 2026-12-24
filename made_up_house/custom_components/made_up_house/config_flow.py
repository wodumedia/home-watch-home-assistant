"""Sets up the made-up house. There is nothing to ask."""

from typing import Any

from homeassistant.config_entries import ConfigFlow, ConfigFlowResult


class MadeUpHouseFlow(ConfigFlow, domain="made_up_house"):
    """Make the one house."""

    async def async_step_import(self, _: dict[str, Any]) -> ConfigFlowResult:
        """Make it."""
        await self.async_set_unique_id("made_up_house")
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="Made-up house", data={})
