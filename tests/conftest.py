"""A real Home Assistant with the made-up house, and the stand-in app."""

import asyncio
from collections.abc import AsyncGenerator, Callable
import time
from typing import Any

from freezegun.api import FrozenDateTimeFactory
from homeassistant.config_entries import SOURCE_USER, ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
import pytest
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.home_watch.catalog import device_id
from custom_components.home_watch.const import DOMAIN
from custom_components.home_watch.house import House
from made_up_house.stand_in_app import HouseRecord, StandInApp

# Everything the first list offers, by kind.
SEE = {
    "water": ["kitchen_leak", "heater_leak", "laundry_leak"],
    "valve": ["water"],
    "humidity": ["bedroom_humidity", "closet_humidity"],
    "temperature": ["bedroom_temperature"],
    "thermostat": ["hallway", "upstairs"],
    "power": ["power"],
    "connection": ["internet"],
    "garage": ["garage"],
    "gate": ["gate"],
    "light": ["porch", "living", "garden"],
    "shade": ["shade"],
    "camera": ["driveway"],
    "battery": ["kitchen_battery", "heater_battery"],
}
# The garden light can be seen, and not switched.
SWITCH = {
    "light": ["porch", "living"],
    "thermostat": ["hallway", "upstairs"],
    "valve": ["water"],
    "low": 60,
    "high": 82,
}
NEVER = ["front_lock", "alarm", "smoke", "front_door", "movement", "plug", "hue_lamp"]


@pytest.fixture
def hass_config_dir(hass_tmp_config_dir: str) -> str:
    """Give every test its own folder."""
    return hass_tmp_config_dir


@pytest.fixture(autouse=True)
def _ready(enable_custom_integrations: None, socket_enabled: None) -> None:
    """Let Home Assistant find the add-on, and let it call this computer."""


class Stage:
    """The made-up house, the add-on in it, and the app, in one hand."""

    def __init__(
        self, hass: HomeAssistant, app: StandInApp, freezer: FrozenDateTimeFactory
    ) -> None:
        """Remember the players."""
        self.hass = hass
        self.app = app
        self.freezer = freezer
        self.entry: ConfigEntry | None = None

    @property
    def house(self) -> House:
        """Return the running add-on."""
        return self.entry.runtime_data

    @property
    def record(self) -> HouseRecord:
        """Return what the app knows."""
        return self.app.houses[self.entry.data["house"]]

    # Setting up

    def key(self, thing: str) -> str:
        """Return what a tick box stands for."""
        registry = er.async_get(self.hass)
        return next(
            entry.id
            for entry in registry.entities.values()
            if entry.platform == "made_up_house" and entry.unique_id == thing
        )

    def entity(self, thing: str) -> str:
        """Return the name in Home Assistant."""
        return er.async_get(self.hass).async_get(self.key(thing)).entity_id

    def id(self, thing: str) -> str:
        """Return the id the app knows."""
        return device_id(self.entry.data["house"], self.key(thing))

    def see(self, ticks: dict[str, list[str]]) -> dict[str, Any]:
        """Return the first list, filled in."""
        return {
            kind: {"devices": [self.key(thing) for thing in ticks.get(kind, [])]}
            for kind in SEE
        }

    def switch(self, ticks: dict[str, Any]) -> dict[str, Any]:
        """Return the second list, filled in."""
        return {
            name: [self.key(thing) for thing in value]
            if isinstance(value, list)
            else value
            for name, value in ticks.items()
        }

    async def start_flow(self) -> dict[str, Any]:
        """Open the first screen."""
        return await self.hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}
        )

    async def fill_in(self, flow_id: str, answers: dict[str, Any]) -> dict[str, Any]:
        """Fill in a screen."""
        return await self.hass.config_entries.flow.async_configure(flow_id, answers)

    async def connect(
        self,
        see: dict[str, list[str]] | None = None,
        switch: dict[str, Any] | None = None,
    ) -> None:
        """Go through all the screens and wait until the house is known."""
        flow = await self.start_flow()
        code = self.app.make_code()
        form = {"code": code, "address": self.app.address}
        result = await self.fill_in(flow["flow_id"], form)
        assert result["step_id"] == "see", result
        result = await self.fill_in(flow["flow_id"], self.see(see or SEE))
        if result["type"] is FlowResultType.FORM:
            ticks = self.switch(SWITCH if switch is None else switch)
            result = await self.fill_in(flow["flow_id"], ticks)
        assert result["type"] is FlowResultType.CREATE_ENTRY, result
        self.entry = result["result"]
        await self.until(lambda: self.record.now)
        await self.until(lambda: self.app.is_line_open(self.record))
        await self.settle()

    # Playing

    async def do(self, what: str, thing: str, **change: Any) -> None:
        """Let something happen in the house."""
        await self.hass.services.async_call(
            "made_up_house",
            "do",
            {"what": what, "thing": thing, "change": change},
            blocking=True,
        )

    def truth(self, thing: str) -> dict[str, Any]:
        """Return how a thing really is."""
        made_up = self.hass.config_entries.async_entries("made_up_house")[0]
        return made_up.runtime_data.things[thing].state

    async def press(self, kind: str, thing: str, **fields: Any) -> int | None:
        """Press a button in the app."""
        return await self.app.press(self.record, kind, device=self.id(thing), **fields)

    def results(self, number: int | None) -> list[str]:
        """Return what became of a command."""
        return self.app.result_of(self.record, number)

    def readings(self, thing: str) -> list[dict[str, Any]]:
        """Return the events about a thing."""
        return [
            event
            for event in self.record.events
            if event["kind"] == "reading" and event["device"] == self.id(thing)
        ]

    def shown(self, thing: str) -> dict[str, Any]:
        """Return what the last full list says about a thing."""
        return self.record.devices[self.id(thing)]

    # Time

    async def breathe(self) -> None:
        """Let a few real milliseconds go by. The clock of the test stands still."""
        await self.hass.async_block_till_done()
        await self.hass.loop.run_in_executor(None, time.sleep, 0.001)

    async def until(self, true: Callable[[], Any], seconds: float = 15) -> None:
        """Wait until something is so."""
        for _ in range(int(seconds * 200)):
            if true():
                return
            await self.breathe()
        raise AssertionError("it never came to that")

    async def settle(self) -> None:
        """Wait until nothing moves any more."""
        quiet = 0
        before = None
        while quiet < 8:
            await self.breathe()
            running = self.entry and self.entry.state.name == "LOADED"
            busy = running and self.house._wake.is_set()
            now = (self.app.served, self.app.busy, busy)
            quiet = quiet + 1 if now == before and not busy and not self.app.busy else 0
            before = now

    async def pass_time(self, seconds: float, step: float = 5) -> None:
        """Let time go by, in steps."""
        while seconds > 0:
            self.freezer.tick(min(step, seconds))
            seconds -= step
            async_fire_time_changed(self.hass)
            await self.settle()

    async def restart(self, meanwhile: Callable[[], None] | None = None) -> None:
        """Stop the add-on and start it again."""
        await self.hass.config_entries.async_unload(self.entry.entry_id)
        if meanwhile:
            meanwhile()
        await self.hass.config_entries.async_setup(self.entry.entry_id)
        await self.settle()


@pytest.fixture
async def app() -> AsyncGenerator[StandInApp]:
    """Start the stand-in app."""
    app = StandInApp()
    await app.start()
    yield app
    await app.stop()


@pytest.fixture
async def stage(
    hass: HomeAssistant, app: StandInApp, freezer: FrozenDateTimeFactory
) -> AsyncGenerator[Stage]:
    """Build the made-up house. The add-on is not connected yet."""
    hass.config.units = US_CUSTOMARY_SYSTEM
    assert await async_setup_component(hass, "made_up_house", {})
    await hass.async_block_till_done()
    stage = Stage(hass, app, freezer)
    yield stage
    if stage.entry and stage.entry.state.name == "LOADED":
        await hass.config_entries.async_unload(stage.entry.entry_id)
    await asyncio.sleep(0)


@pytest.fixture
async def connected(stage: Stage) -> Stage:
    """Connect the house, with every kind of thing ticked."""
    await stage.connect()
    return stage
