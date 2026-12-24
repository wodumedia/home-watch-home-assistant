"""What stands in the made-up house. Nothing here exists.

A thing has a real state and a state it reports. They are the same until
somebody makes it silent, stuck, lying or guessing.
"""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.event import async_call_later

SLOW_SECONDS = 10
VALVE_SECONDS = 2


@dataclass
class Thing:
    """One invented device, or one reading of it."""

    key: str
    platform: str
    name: str | None
    room: str | None
    device: str
    state: dict[str, Any]
    maker: str = "Example Devices"
    device_class: str | None = None
    unit: str | None = None
    fault: str | None = None
    shown: dict[str, Any] = field(default_factory=dict)
    tell: Callable[[], None] | None = None

    def __post_init__(self) -> None:
        """Begin honest."""
        self.shown = dict(self.state)

    @property
    def answers(self) -> bool:
        """Tell whether it is online."""
        return self.fault != "silent"


def furnish() -> list[Thing]:
    """Return everything in the house."""
    nest = "Google Nest"
    return [
        # Water
        Thing("kitchen_leak", "binary_sensor", "Leak", "Kitchen", "Kitchen sink sensor", {"on": False}, device_class="moisture"),
        Thing("kitchen_battery", "sensor", "Battery", "Kitchen", "Kitchen sink sensor", {"value": 91}, device_class="battery", unit="%"),
        Thing("heater_leak", "binary_sensor", "Leak", "Utility room", "Water heater sensor", {"on": False}, device_class="moisture"),
        Thing("heater_battery", "binary_sensor", "Battery low", "Utility room", "Water heater sensor", {"on": False}, device_class="battery"),
        Thing("laundry_leak", "binary_sensor", "Leak", "Laundry", "Laundry sensor", {"on": False}, device_class="moisture"),
        Thing("water", "valve", None, "Utility room", "Main water valve", {"position": "open"}, device_class="water"),
        # Air
        Thing("bedroom_humidity", "sensor", "Humidity", "Bedroom", "Bedroom sensor", {"value": 52.0}, device_class="humidity", unit="%"),
        Thing("bedroom_temperature", "sensor", "Temperature", "Bedroom", "Bedroom sensor", {"value": 77.2}, device_class="temperature", unit="°F"),
        Thing("closet_humidity", "sensor", "Humidity", "Bedroom", "Closet sensor", {"value": 55.0}, device_class="humidity", unit="%"),
        Thing("hallway", "climate", None, "Hallway", "Hallway thermostat", {"mode": "cool", "current": 77, "humidity": 54, "target": 78, "low": None, "high": None}, maker=nest),
        Thing("upstairs", "climate", None, "Upstairs", "Upstairs thermostat", {"mode": "heat_cool", "current": 76, "humidity": None, "target": None, "low": 68, "high": 80}),
        # Power and internet
        Thing("power", "binary_sensor", None, None, "House power", {"on": True}, device_class="power"),
        Thing("internet", "binary_sensor", None, None, "Internet box", {"on": True}, device_class="connectivity"),
        # Openings
        Thing("garage", "cover", None, "Garage", "Garage door", {"position": "closed"}, device_class="garage"),
        Thing("gate", "cover", None, None, "Driveway gate", {"position": "closed"}, device_class="gate"),
        Thing("shade", "cover", None, "Living room", "Living room shade", {"position": "open"}, device_class="shade"),
        # Lights
        Thing("porch", "light", None, None, "Porch light", {"on": False}),
        Thing("living", "light", None, "Living room", "Living room light", {"on": False}),
        Thing("garden", "light", None, None, "Garden light", {"on": True}),
        # Eyes
        Thing("driveway", "camera", None, None, "Driveway camera", {}),
        # What the app may never see
        Thing("front_lock", "lock", None, "Hallway", "Front door lock", {"locked": True}),
        Thing("alarm", "alarm_control_panel", None, "Hallway", "Alarm system", {"armed": True}),
        Thing("smoke", "binary_sensor", None, "Hallway", "Smoke detector", {"on": False}, device_class="smoke"),
        Thing("front_door", "binary_sensor", None, "Hallway", "Front door", {"on": False}, device_class="door"),
        Thing("movement", "binary_sensor", None, "Hallway", "Hallway movement", {"on": False}, device_class="motion"),
        Thing("plug", "switch", None, "Garage", "Garage door relay", {"on": False}),
        Thing("hue_lamp", "light", None, "Living room", "Reading lamp", {"on": False}, maker="Signify Netherlands B.V."),
    ]  # fmt: skip


class MadeUpHouse:
    """The house, and what can go wrong in it."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Furnish the house."""
        self.hass = hass
        self.things = {thing.key: thing for thing in furnish()}
        # Like a real leak kit: sensor and valve need no internet for this.
        self.valve_closes_itself = True

    @callback
    def happen(self, key: str, change: dict[str, Any]) -> None:
        """Let something really happen."""
        thing = self.things[key]
        thing.state.update(change)
        if thing.fault not in ("silent", "stuck", "lying", "guessing"):
            self._show(thing, thing.state)
        if thing.device_class == "moisture" and change.get("on"):
            valve = self.things["water"]
            if self.valve_closes_itself and valve.fault not in ("stuck", "guessing"):
                valve.state["position"] = "closed"
                if valve.answers:
                    self._show(valve, valve.state)

    @callback
    def fail(self, key: str, fault: str | None) -> None:
        """Give something a fault, or make it well again."""
        thing = self.things[key]
        thing.fault = fault
        if fault is None:
            thing.shown = dict(thing.state)
        self._tell(thing)

    @callback
    def lie(self, key: str, shown: dict[str, Any]) -> None:
        """Let something report what is not so."""
        thing = self.things[key]
        thing.fault = "lying"
        self._show(thing, shown)

    async def ask(self, key: str, change: dict[str, Any]) -> None:
        """Do what Home Assistant asks, or do it badly."""
        thing = self.things[key]
        match thing.fault:
            case "silent" | "stuck":
                return
            case "refusing":
                raise HomeAssistantError(f"{thing.device} refused")
            case "lying" | "guessing":
                self._show(thing, change)
                return
        moving = {"open": "opening", "closed": "closing"}.get(change.get("position"))
        if thing.fault != "slow" and moving is None:
            self.happen(key, change)
            return
        if moving:
            self._show(thing, {"position": moving})
        seconds = SLOW_SECONDS if thing.fault == "slow" else VALVE_SECONDS

        @callback
        def finish(_: Any) -> None:
            self.happen(key, change)

        async_call_later(self.hass, seconds, finish)

    def look(self) -> dict[str, Any]:
        """Return how everything really is, and what it reports."""
        return {
            key: {
                "name": " ".join(filter(None, (thing.device, thing.name))),
                "really": thing.state,
                "reports": thing.shown if thing.answers else None,
                "fault": thing.fault,
            }
            for key, thing in self.things.items()
        }

    @callback
    def _show(self, thing: Thing, shown: dict[str, Any]) -> None:
        """Let something report."""
        thing.shown = {**thing.shown, **shown}
        self._tell(thing)

    @callback
    def _tell(self, thing: Thing) -> None:
        """Pass it on to Home Assistant."""
        if thing.tell:
            thing.tell()
