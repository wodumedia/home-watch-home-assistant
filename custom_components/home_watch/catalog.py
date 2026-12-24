"""What the app may see, what it may switch, and how a device is described.

Everything that is not named here does not exist for the app. That is on
purpose: a list of what is allowed cannot forget to forbid something.
"""

from dataclasses import dataclass
import hashlib
import math
from typing import Any

from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant, State
from homeassistant.helpers import (
    area_registry as ar,
    device_registry as dr,
    entity_registry as er,
)

# The order in which the tick lists show them.
KINDS = (
    "water",
    "valve",
    "humidity",
    "temperature",
    "thermostat",
    "power",
    "connection",
    "garage",
    "gate",
    "light",
    "shade",
    "camera",
    "battery",
)
SWITCHABLE_KINDS = ("light", "thermostat", "valve")

# Philips Hue forbids this use in its terms. A group can report "on" when its
# lamps are off, and can hide a device that is not allowed.
NEVER_PLATFORMS = {"hue", "group", "scene", "script"}
NEVER_MAKERS = ("signify", "philips hue")

# These run whatever somebody wrote into them, so the app cannot switch them.
NEVER_SWITCHED_PLATFORMS = {"template"}

# Wall switches of these makers are light switches. Any other switch can be
# anything, a garage door too. "Show as: Light" in Home Assistant makes it one.
LIGHT_SWITCH_PLATFORMS = {"lutron", "lutron_caseta", "homeworks"}

BINARY_SENSORS = {
    "moisture": "water",
    "garage_door": "garage",
    "battery": "battery",
    "connectivity": "connection",
    "power": "power",
    "plug": "power",
}
SENSORS = {
    "humidity": "humidity",
    "temperature": "temperature",
    "battery": "battery",
}
COVERS = {
    "garage": "garage",
    "gate": "gate",
    "awning": "shade",
    "blind": "shade",
    "curtain": "shade",
    "shade": "shade",
    "shutter": "shade",
}
TEMPERATURE_UNITS = ("°F", "°C")
VALVE_CAN_CLOSE = 2


@dataclass(frozen=True, slots=True)
class Reading:
    """The state of a device at one moment."""

    answers: bool
    value: dict[str, Any] | None


NOT_ANSWERING = Reading(False, None)


def device_key(hass: HomeAssistant, entity_id: str) -> str:
    """Return what is remembered for a tick. It survives a new entity name."""
    entry = er.async_get(hass).async_get(entity_id)
    return entry.id if entry else entity_id


def reading_of(hass: HomeAssistant, key: str, kind: str) -> Reading:
    """Return the state of a ticked device.

    A device that has become something else since it was ticked is not passed on.
    """
    entity_id = find(hass, key)
    if entity_id is None or kind_of(hass, entity_id) != kind:
        return NOT_ANSWERING
    return read(hass, hass.states.get(entity_id), kind)


def find(hass: HomeAssistant, key: str) -> str | None:
    """Return the entity that belongs to a tick."""
    if entry := er.async_get(hass).async_get(key):
        return entry.entity_id
    return key if "." in key else None


def _maker(hass: HomeAssistant, entry: er.RegistryEntry | None) -> str:
    """Return the maker of a device in lower case."""
    if entry is None or entry.device_id is None:
        return ""
    device = dr.async_get(hass).async_get(entry.device_id)
    return (device.manufacturer or "").casefold() if device else ""


def _device_class(state: State, entry: er.RegistryEntry | None) -> str | None:
    """Return the device class, as somebody in the house may have set it."""
    if entry and entry.device_class:
        return entry.device_class
    return state.attributes.get("device_class") or (
        entry.original_device_class if entry else None
    )


def kind_of(hass: HomeAssistant, entity_id: str) -> str | None:
    """Return the kind of a device, or None when the app may not see it."""
    if (state := hass.states.get(entity_id)) is None:
        return None
    entry = er.async_get(hass).async_get(entity_id)
    platform = entry.platform if entry else None
    if platform in NEVER_PLATFORMS or "entity_id" in state.attributes:
        return None
    if any(name in _maker(hass, entry) for name in NEVER_MAKERS):
        return None

    device_class = _device_class(state, entry)
    match state.domain:
        case "binary_sensor":
            return BINARY_SENSORS.get(device_class)
        case "sensor":
            kind = SENSORS.get(device_class)
            unit = state.attributes.get("unit_of_measurement")
            if kind == "temperature" and unit not in TEMPERATURE_UNITS:
                return None
            return kind
        case "cover":
            return COVERS.get(device_class)
        case "valve":
            return None if device_class == "gas" else "valve"
        case "climate":
            return "thermostat"
        case "light":
            return "light"
        case "switch":
            return "light" if platform in LIGHT_SWITCH_PLATFORMS else None
        case "camera":
            return "camera"
    return None


def only_assumed(state: State) -> bool:
    """Tell whether Home Assistant guesses, because the device never reports.

    After "close" such a valve is "closed" at once, whatever it really did.
    """
    return bool(state.attributes.get("assumed_state"))


def may_be_switched(hass: HomeAssistant, entity_id: str) -> bool:
    """Tell whether a device can be on the second tick list."""
    kind = kind_of(hass, entity_id)
    if kind not in SWITCHABLE_KINDS:
        return False
    entry = er.async_get(hass).async_get(entity_id)
    if entry and entry.platform in NEVER_SWITCHED_PLATFORMS:
        return False
    if kind == "valve":
        state = hass.states.get(entity_id)
        features = state.attributes.get("supported_features", 0) if state else 0
        return bool(features & VALVE_CAN_CLOSE)
    return True


def offered(hass: HomeAssistant) -> dict[str, list[str]]:
    """Return every entity the app may see, by kind."""
    result: dict[str, list[str]] = {kind: [] for kind in KINDS}
    for state in hass.states.async_all():
        entity_id = state.entity_id
        if not only_assumed(state) and (kind := kind_of(hass, entity_id)):
            result[kind].append(entity_id)
    for entity_ids in result.values():
        entity_ids.sort(key=lambda entity_id: label(hass, entity_id).casefold())
    return result


def _room(hass: HomeAssistant, entry: er.RegistryEntry | None) -> str | None:
    """Return the name of the room a device is in."""
    if entry is None:
        return None
    area_id = entry.area_id
    if area_id is None and entry.device_id:
        device = dr.async_get(hass).async_get(entry.device_id)
        area_id = device.area_id if device else None
    area = ar.async_get(hass).async_get_area(area_id) if area_id else None
    return area.name if area else None


def _name(hass: HomeAssistant, key: str) -> str:
    """Return the name of a device as Home Assistant shows it."""
    registry = er.async_get(hass)
    entry = registry.async_get(key)
    if entry and (name := er.async_get_full_entity_name(hass, entry)):
        return name
    state = hass.states.get(entry.entity_id if entry else key)
    return state.name if state else key


def label(hass: HomeAssistant, key: str) -> str:
    """Return the text beside a tick box."""
    name = _name(hass, key)
    room = _room(hass, er.async_get(hass).async_get(key))
    if room and room.casefold() not in name.casefold():
        name = f"{name} ({room})"
    entity_id = find(hass, key)
    state = hass.states.get(entity_id) if entity_id else None
    if state is None:
        return f"{name} (not there now)"
    if state.state == STATE_UNAVAILABLE:
        return f"{name} (not answering now)"
    return name


def _number(text: Any, digits: int = 1) -> float | None:
    """Read a number, or return None."""
    try:
        number = float(text)
    except TypeError, ValueError:
        return None
    return round(number, digits) if math.isfinite(number) else None


def _binary_value(kind: str, state: str) -> dict[str, Any] | None:
    """Return the value of a sensor that knows two states."""
    if state not in ("on", "off"):
        return None
    on = state == "on"
    match kind:
        case "water":
            return {"wet": on}
        case "garage":
            return {"position": "open" if on else "closed"}
        case "battery":
            return {"low": on}
        case "connection":
            return {"connected": on}
    return {"on": on}


def read(hass: HomeAssistant, state: State | None, kind: str) -> Reading:
    """Return what a device says, without anything the app did not ask for."""
    if state is None or state.state in (STATE_UNAVAILABLE, STATE_UNKNOWN):
        return NOT_ANSWERING
    if only_assumed(state):
        return NOT_ANSWERING
    attributes = state.attributes
    value: dict[str, Any] | None = None
    if state.domain == "binary_sensor":
        value = _binary_value(kind, state.state)
    elif kind in ("humidity", "battery"):
        if (percent := _number(state.state)) is not None:
            value = {"percent": percent}
    elif kind == "temperature":
        if (degrees := _number(state.state)) is not None:
            value = {
                "degrees": degrees,
                "unit": attributes.get("unit_of_measurement"),
            }
    elif kind == "thermostat":
        value = {
            "degrees": _number(attributes.get("current_temperature")),
            "percent": _number(attributes.get("current_humidity")),
            "target": _number(attributes.get("temperature")),
            "low": _number(attributes.get("target_temp_low")),
            "high": _number(attributes.get("target_temp_high")),
            "mode": state.state,
            "doing": attributes.get("hvac_action"),
            "unit": hass.config.units.temperature_unit,
        }
    elif kind == "light":
        value = {"on": state.state == "on"}
    elif kind in ("valve", "garage", "gate"):
        value = {"position": state.state}
    elif kind == "shade":
        value = {
            "position": state.state,
            "percent": _number(attributes.get("current_position"), 0),
        }
    elif kind == "camera":
        value = {}
    return Reading(True, value) if value is not None else NOT_ANSWERING


def differs(kind: str, old: Reading, new: Reading) -> bool:
    """Tell whether a change is worth sending at once."""
    if old.value is None or new.value is None or old.answers != new.answers:
        return old != new
    if kind == "shade" and new.value["position"] in ("opening", "closing"):
        return old.value["position"] != new.value["position"]
    step = {"degrees": 0.5 if new.value.get("unit") == "°F" else 0.3, "percent": 1}
    for name in old.value.keys() | new.value.keys():
        before, after = old.value.get(name), new.value.get(name)
        if name in step and before is not None and after is not None:
            if abs(after - before) >= step[name] - 0.001:
                return True
        elif before != after:
            return True
    return False


def _hide(house: str, key: str) -> str:
    """Make an id that says nothing, and is another one after a new pairing."""
    return hashlib.sha256(f"{house}:{key}".encode()).hexdigest()[:32]


def device_id(house: str, key: str) -> str:
    """Return the id by which the app knows a tick."""
    return _hide(house, key)


def _short(text: str | None) -> str | None:
    """Cut a name to the length the app accepts."""
    return text[:100] if text else None


def describe(hass: HomeAssistant, house: str, key: str, kind: str) -> dict[str, Any]:
    """Return what the app is told about a device, besides its state."""
    entry = er.async_get(hass).async_get(key)
    device = (
        dr.async_get(hass).async_get(entry.device_id)
        if entry and entry.device_id
        else None
    )
    result = {
        "id": device_id(house, key),
        "kind": kind,
        "name": _short(_name(hass, key)),
        "room": _short(_room(hass, entry)),
        "part_of": _hide(house, device.id) if device else None,
        "part_of_name": (
            _short(device.name_by_user or device.name) if device else None
        ),
        "maker": _short(device.manufacturer) if device else None,
        "model": _short(device.model) if device else None,
    }
    if (entry and entry.platform == "nest") or "nest" in _maker(hass, entry).split():
        result["terms"] = "nest"
    return result
