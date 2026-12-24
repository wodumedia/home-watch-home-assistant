"""The screens in Home Assistant: the code, and the two tick lists."""

import logging
import re
from typing import Any

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.const import (
    CONF_ADDRESS,
    CONF_CODE,
    UnitOfTemperature,
    __version__ as HA_VERSION,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.data_entry_flow import section
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
)
import probatio as vol

from . import is_too_old, protocol
from .catalog import (
    KINDS,
    SWITCHABLE_KINDS,
    device_key,
    find,
    label,
    may_be_switched,
    offered,
)
from .const import (
    ADDON_VERSION,
    CONF_APP_KEY,
    CONF_COMPANY,
    CONF_HIGH,
    CONF_HOME,
    CONF_HOUSE,
    CONF_KEY_ID,
    CONF_LIMIT_UNIT,
    CONF_LOW,
    CONF_PRIVATE_KEY,
    CONF_SEE,
    CONF_SWITCH,
    DEFAULT_ADDRESS,
    DOMAIN,
    MAX_DEVICES,
    MINIMUM_HOME_ASSISTANT,
)
from .link import Link, LinkError, NotAccepted, SlowDown, clean_address

_LOGGER = logging.getLogger(__name__)

TICKED = "devices"

# A longer list starts folded, unless something on it is ticked.
SHORT_LIST = 10

# Lowest and highest limit somebody can set, and what is filled in at first.
LIMITS = {
    UnitOfTemperature.FAHRENHEIT: (45, 95, 60, 85),
    UnitOfTemperature.CELSIUS: (7, 35, 16, 29),
}


def _tick_list(options: list[SelectOptionDict]) -> SelectSelector:
    """Return a list of tick boxes."""
    return SelectSelector(
        SelectSelectorConfig(
            options=options, multiple=True, mode=SelectSelectorMode.LIST
        )
    )


class TickLists:
    """The two screens that the first set-up and "Configure" have in common."""

    hass: HomeAssistant
    see: dict[str, str]
    old: dict[str, Any]

    def _see_choices(self) -> dict[str, list[SelectOptionDict]]:
        """Return what can be ticked, and never drop an old tick without a word."""
        old_see: dict[str, str] = self.old.get(CONF_SEE, {})
        choices: dict[str, list[SelectOptionDict]] = {}
        for kind, entity_ids in offered(self.hass).items():
            keys = [device_key(self.hass, entity_id) for entity_id in entity_ids]
            keys += [
                key for key, old in old_see.items() if old == kind and key not in keys
            ]
            if keys:
                choices[kind] = [
                    SelectOptionDict(value=key, label=label(self.hass, key))
                    for key in keys
                ]
        return choices

    def _see_schema(self) -> vol.Schema:
        """Return the first list, by kind. Nothing is ticked beforehand."""
        old_see: dict[str, str] = self.old.get(CONF_SEE, {})
        fields: dict[Any, Any] = {}
        for kind, options in self._see_choices().items():
            ticked = [key for key, old in old_see.items() if old == kind]
            fields[vol.Required(kind)] = section(
                vol.Schema({vol.Optional(TICKED, default=ticked): _tick_list(options)}),
                {"collapsed": not ticked and len(options) > SHORT_LIST},
            )
        return vol.Schema(fields)

    def _take_see(self, user_input: dict[str, Any]) -> str | None:
        """Keep the first list. Return what is wrong with it."""
        self.see = {
            key: kind
            for kind in KINDS
            for key in user_input.get(kind, {}).get(TICKED, [])
        }
        if not self.see:
            return "nothing_ticked"
        return "too_many" if len(self.see) > MAX_DEVICES else None

    def _switch_choices(self) -> dict[str, list[SelectOptionDict]]:
        """Return what can be on the second list: only what is on the first."""
        old_switch: list[str] = self.old.get(CONF_SWITCH, [])
        choices: dict[str, list[SelectOptionDict]] = {}
        for key, kind in self.see.items():
            if kind not in SWITCHABLE_KINDS:
                continue
            entity_id = find(self.hass, key)
            if key in old_switch or (
                entity_id and may_be_switched(self.hass, entity_id)
            ):
                choices.setdefault(kind, []).append(
                    SelectOptionDict(value=key, label=label(self.hass, key))
                )
        return choices

    def _switch_schema(self) -> vol.Schema:
        """Return the second list, and the limits for thermostats."""
        old_switch: list[str] = self.old.get(CONF_SWITCH, [])
        choices = self._switch_choices()
        fields: dict[Any, Any] = {}
        for kind in SWITCHABLE_KINDS:
            if options := choices.get(kind):
                ticked = [o["value"] for o in options if o["value"] in old_switch]
                fields[vol.Optional(kind, default=ticked)] = _tick_list(options)
        if "thermostat" in choices:
            unit = self.hass.config.units.temperature_unit
            lowest, highest, low, high = LIMITS[unit]
            if self.old.get(CONF_LIMIT_UNIT) == unit:
                low, high = self.old[CONF_LOW], self.old[CONF_HIGH]
            number = NumberSelector(
                NumberSelectorConfig(
                    min=lowest,
                    max=highest,
                    step=1,
                    mode=NumberSelectorMode.BOX,
                    unit_of_measurement=unit,
                )
            )
            fields[vol.Required(CONF_LOW, default=low)] = number
            fields[vol.Required(CONF_HIGH, default=high)] = number
        return vol.Schema(fields)

    def _options(self, user_input: dict[str, Any]) -> dict[str, Any] | None:
        """Return what is kept, or None when the limits are the wrong way round."""
        options: dict[str, Any] = {
            CONF_SEE: self.see,
            CONF_SWITCH: [
                key for kind in SWITCHABLE_KINDS for key in user_input.get(kind, [])
            ],
        }
        if user_input.get("thermostat"):
            low, high = user_input[CONF_LOW], user_input[CONF_HIGH]
            if low >= high:
                return None
            options |= {
                CONF_LOW: low,
                CONF_HIGH: high,
                CONF_LIMIT_UNIT: self.hass.config.units.temperature_unit,
            }
        return options


class HomeWatchConfigFlow(TickLists, ConfigFlow, domain=DOMAIN):
    """Connect this house with a code."""

    VERSION = 1

    def __init__(self) -> None:
        """Start without a connection."""
        self.see = {}
        self.old = {}
        # One key for all tries: when an answer gets lost, the app gives the
        # same answer to the same code and the same key once more.
        self._private_key = protocol.new_private_key()
        self._data: dict[str, Any] = {}
        self._finished = False

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> HomeWatchOptionsFlow:
        """Return the screens behind "Configure"."""
        return HomeWatchOptionsFlow()

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for the code."""
        if is_too_old():
            return self.async_abort(
                reason="old_home_assistant",
                description_placeholders={"minimum": MINIMUM_HOME_ASSISTANT},
            )
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = await self._pair(user_input)
            if not errors:
                await self.async_set_unique_id(self._data[CONF_HOUSE])
                self._abort_if_unique_id_configured()
                return await self.async_step_see()
        schema = vol.Schema(
            {
                vol.Required(CONF_CODE): str,
                vol.Required(CONF_ADDRESS, default=DEFAULT_ADDRESS): str,
            }
        )
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
        )

    async def _pair(self, user_input: dict[str, Any]) -> dict[str, str]:
        """Show the code to the app and keep its answer. Return what is wrong."""
        if (address := clean_address(user_input[CONF_ADDRESS])) is None:
            return {CONF_ADDRESS: "invalid_address"}
        if (code := protocol.clean_code(user_input[CONF_CODE])) is None:
            return {CONF_CODE: "invalid_code"}
        link = Link(async_get_clientsession(self.hass), address, self._private_key)
        try:
            answer = await link.call(
                "pair",
                {
                    "code": code,
                    "public_key": protocol.public_half(self._private_key),
                    "addon": ADDON_VERSION,
                    "home_assistant": HA_VERSION,
                },
            )
        except NotAccepted as err:
            known = ("code_refused", "old_addon", "old_home_assistant")
            return {"base": err.reason if err.reason in known else "cannot_connect"}
        except SlowDown:
            return {"base": "slow_down"}
        except LinkError as err:
            _LOGGER.debug("Pairing did not work: %s", err)
            return {"base": "cannot_connect"}
        key = answer.get("key")
        if (
            not isinstance(key, dict)
            or not isinstance(key.get("id"), str)
            or not protocol.is_public_key(key.get("public_key"))
            or not re.fullmatch(r"[A-Za-z0-9_-]{8,64}", str(answer.get("house")))
        ):
            return {"base": "cannot_connect"}
        self._data = {
            CONF_ADDRESS: address,
            CONF_PRIVATE_KEY: self._private_key,
            CONF_HOUSE: answer["house"],
            CONF_KEY_ID: key["id"],
            CONF_APP_KEY: key["public_key"],
            CONF_COMPANY: str(answer.get("company") or "Home Watch")[:100],
            CONF_HOME: str(answer.get("home") or "Home")[:100],
        }
        return {}

    async def async_step_see(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask what the company may see."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if not (error := self._take_see(user_input)):
                return await self.async_step_switch()
            errors["base"] = error
        schema = self._see_schema()
        if not schema.schema:
            return self.async_abort(reason="nothing_to_see")
        return self.async_show_form(
            step_id="see",
            data_schema=self.add_suggested_values_to_schema(schema, user_input),
            errors=errors,
            description_placeholders={
                CONF_COMPANY: self._data[CONF_COMPANY],
                CONF_HOME: self._data[CONF_HOME],
            },
        )

    async def async_step_switch(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask what the company may switch."""
        errors: dict[str, str] = {}
        if user_input is None and not self._switch_choices():
            user_input = {}
        if user_input is not None:
            if (options := self._options(user_input)) is not None:
                self._finished = True
                return self.async_create_entry(
                    title=f"{self._data[CONF_HOME]} ({self._data[CONF_COMPANY]})",
                    data=self._data,
                    options=options,
                )
            errors["base"] = "limits"
        return self.async_show_form(
            step_id="switch",
            data_schema=self.add_suggested_values_to_schema(
                self._switch_schema(), user_input
            ),
            errors=errors,
            description_placeholders={CONF_COMPANY: self._data[CONF_COMPANY]},
        )

    @callback
    def async_remove(self) -> None:
        """Say goodbye when somebody closes the screens halfway."""
        if self._data and not self._finished:
            self.hass.async_create_task(self._goodbye(), "Home Watch: goodbye")

    async def _goodbye(self) -> None:
        """Tell the app that this connection is given up."""
        link = Link(
            async_get_clientsession(self.hass),
            self._data[CONF_ADDRESS],
            self._private_key,
            self._data[CONF_HOUSE],
        )
        try:
            await link.call("end", {"reason": "removed"})
        except LinkError:
            _LOGGER.debug("The app did not hear the goodbye; it cleans up in an hour")


class HomeWatchOptionsFlow(TickLists, OptionsFlowWithReload):
    """Change the ticks."""

    def __init__(self) -> None:
        """Start without changes."""
        self.see = {}

    @property
    def old(self) -> dict[str, Any]:
        """Return the ticks as they are."""
        return dict(self.config_entry.options)

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask what the company may see."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if not (error := self._take_see(user_input)):
                return await self.async_step_switch()
            errors["base"] = error
        return self.async_show_form(
            step_id="init",
            data_schema=self.add_suggested_values_to_schema(
                self._see_schema(), user_input
            ),
            errors=errors,
            description_placeholders={
                CONF_COMPANY: self.config_entry.data[CONF_COMPANY],
                CONF_HOME: self.config_entry.data[CONF_HOME],
            },
        )

    async def async_step_switch(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask what the company may switch."""
        errors: dict[str, str] = {}
        if user_input is None and not self._switch_choices():
            user_input = {}
        if user_input is not None:
            if (options := self._options(user_input)) is not None:
                return self.async_create_entry(data=options)
            errors["base"] = "limits"
        return self.async_show_form(
            step_id="switch",
            data_schema=self.add_suggested_values_to_schema(
                self._switch_schema(), user_input
            ),
            errors=errors,
            description_placeholders={
                CONF_COMPANY: self.config_entry.data[CONF_COMPANY]
            },
        )
