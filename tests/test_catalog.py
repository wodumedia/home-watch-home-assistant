"""What can be ticked at all, whatever stands in a house."""

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest
from pytest_homeassistant.common import MockConfigEntry

from custom_components.home_watch.catalog import (
    KINDS,
    NOT_ANSWERING,
    SWITCHABLE_KINDS,
    Reading,
    describe,
    device_key,
    differs,
    kind_of,
    may_be_switched,
    offered,
    read,
)


def put(
    hass: HomeAssistant,
    domain: str,
    state: str,
    platform: str = "example",
    maker: str = "Example Devices",
    **attributes: Any,
) -> str:
    """Put a device in Home Assistant."""
    entry = MockConfigEntry(domain=platform)
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(platform, f"{domain}-{len(hass.states.async_all())}")},
        manufacturer=maker,
        name="Something",
    )
    entity_id = (
        er.async_get(hass)
        .async_get_or_create(
            domain,
            platform,
            f"{domain}-{len(hass.states.async_all())}",
            config_entry=entry,
            device_id=device.id,
        )
        .entity_id
    )
    hass.states.async_set(entity_id, state, attributes)
    return entity_id


@pytest.mark.parametrize(
    ("domain", "state", "attributes"),
    [
        ("lock", "locked", {}),
        ("alarm_control_panel", "armed_away", {}),
        ("script", "off", {}),
        ("automation", "on", {}),
        ("scene", "2026-01-01T00:00:00", {}),
        ("button", "unknown", {}),
        ("person", "home", {}),
        ("device_tracker", "home", {}),
        ("media_player", "on", {}),
        ("siren", "off", {}),
        ("vacuum", "docked", {}),
        ("fan", "on", {}),
        ("water_heater", "on", {}),
        ("switch", "off", {}),
        ("input_boolean", "on", {}),
        ("cover", "closed", {"device_class": "door"}),
        ("cover", "closed", {"device_class": "window"}),
        ("cover", "closed", {}),
        ("valve", "open", {"device_class": "gas", "supported_features": 3}),
        ("binary_sensor", "on", {"device_class": "door"}),
        ("binary_sensor", "on", {"device_class": "motion"}),
        ("binary_sensor", "on", {"device_class": "occupancy"}),
        ("binary_sensor", "on", {"device_class": "smoke"}),
        ("binary_sensor", "on", {"device_class": "gas"}),
        ("binary_sensor", "on", {"device_class": "window"}),
        ("binary_sensor", "on", {}),
        ("sensor", "5", {"device_class": "power"}),
        ("sensor", "300", {"device_class": "temperature", "unit_of_measurement": "K"}),
        ("sensor", "text", {}),
    ],
)
def test_cannot_be_seen(
    hass: HomeAssistant, domain: str, state: str, attributes: dict[str, Any]
) -> None:
    """None of these is offered, so nobody can tick them by mistake."""
    entity_id = put(hass, domain, state, **attributes)
    assert kind_of(hass, entity_id) is None
    assert not may_be_switched(hass, entity_id)
    assert not any(offered(hass).values())


@pytest.mark.parametrize(
    ("platform", "maker", "attributes"),
    [
        ("hue", "Signify Netherlands B.V.", {}),
        ("hue", "Anybody", {}),
        ("matter", "Signify Netherlands B.V.", {}),
        ("homekit_controller", "Philips Hue", {}),
        ("group", "Example Devices", {}),
        ("example", "Example Devices", {"entity_id": ["light.one", "light.two"]}),
    ],
)
def test_hue_and_groups(
    hass: HomeAssistant, platform: str, maker: str, attributes: dict[str, Any]
) -> None:
    """Philips Hue is out by every way it can come in. Groups hide what is in them."""
    entity_id = put(hass, "light", "on", platform, maker, **attributes)
    assert kind_of(hass, entity_id) is None


def test_template(hass: HomeAssistant) -> None:
    """A home-made light can be seen. Switching it could run anything."""
    entity_id = put(hass, "light", "on", "template")
    assert kind_of(hass, entity_id) == "light"
    assert not may_be_switched(hass, entity_id)


def test_wall_switches(hass: HomeAssistant) -> None:
    """Only makers whose switches are light switches."""
    assert kind_of(hass, put(hass, "switch", "on", "lutron_caseta")) == "light"
    assert kind_of(hass, put(hass, "switch", "on", "shelly")) is None


@pytest.mark.parametrize(
    ("features", "can"), [(0, False), (1, False), (2, True), (3, True)]
)
def test_valve_that_cannot_close(hass: HomeAssistant, features: int, can: bool) -> None:
    """A valve that only opens is not on the second list."""
    entity_id = put(
        hass, "valve", "open", device_class="water", supported_features=features
    )
    assert kind_of(hass, entity_id) == "valve"
    assert may_be_switched(hass, entity_id) is can


def test_only_three_kinds() -> None:
    """Light, thermostat, valve. Nothing else can ever be switched."""
    assert set(SWITCHABLE_KINDS) == {"light", "thermostat", "valve"}
    assert set(SWITCHABLE_KINDS) < set(KINDS)


@pytest.mark.parametrize(
    ("platform", "maker", "marked"),
    [
        ("nest", "Google Nest", True),
        ("homekit_controller", "Nest", True),
        ("matter", "Google Nest", True),
        ("example", "Honest Devices", False),
    ],
)
def test_nest(hass: HomeAssistant, platform: str, maker: str, marked: bool) -> None:
    """The mark follows the maker, whatever way it is connected."""
    entity_id = put(hass, "climate", "cool", platform, maker)
    told = describe(hass, "h_example", device_key(hass, entity_id), "thermostat")
    assert (told.get("terms") == "nest") is marked


@pytest.mark.parametrize("state", ["unavailable", "unknown", "", "nan", "inf", "wet"])
def test_nothing_usable(hass: HomeAssistant, state: str) -> None:
    """Whatever is not a number is no answer."""
    entity_id = put(hass, "sensor", state, device_class="humidity")
    assert read(hass, hass.states.get(entity_id), "humidity") == NOT_ANSWERING


def test_small_differences() -> None:
    """What is worth a message."""

    def degrees(number: float, unit: str) -> Reading:
        return Reading(True, {"degrees": number, "unit": unit})

    assert not differs("temperature", degrees(70, "°F"), degrees(70.4, "°F"))
    assert differs("temperature", degrees(70, "°F"), degrees(70.5, "°F"))
    assert differs("temperature", degrees(20, "°C"), degrees(20.3, "°C"))
    assert differs("temperature", degrees(20, "°C"), NOT_ANSWERING)
    assert not differs("temperature", NOT_ANSWERING, NOT_ANSWERING)


def test_only_assumed(hass: HomeAssistant) -> None:
    """A device that never reports back cannot be ticked, and says nothing."""
    entity_id = put(hass, "valve", "closed", supported_features=3, assumed_state=True)
    assert offered(hass)["valve"] == []
    assert read(hass, hass.states.get(entity_id), "valve") == NOT_ANSWERING
