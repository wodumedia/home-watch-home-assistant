"""What the app may do in the house, and everything it may not."""

from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
import pytest
from pytest_homeassistant.common import async_capture_events

from .conftest import NEVER, Stage


def payload(stage: Stage, thing: str = "porch", **change: Any) -> dict[str, Any]:
    """Return a good command, changed where a test wants it."""
    record = stage.record
    record.last_number += 1
    return {
        "house": record.id,
        "line": record.line,
        "number": record.last_number,
        "issued": stage.app.now(),
        "kind": "light",
        "device": stage.id(thing),
        "on": True,
        **change,
    }


async def send(stage: Stage, content: dict[str, Any]) -> list[str]:
    """Hand over a signed command and return what became of it."""
    await stage.app.hand_over(stage.record, stage.app.seal(content))
    await stage.settle()
    return stage.results(content["number"])


async def test_light(connected: Stage) -> None:
    """On, off, and the house shows in its own log that it was us."""
    events = async_capture_events(connected.hass, "home_watch_command")
    number = await connected.press("light", "porch", on=True)
    await connected.until(lambda: connected.results(number) == ["taken", "done"])
    assert connected.truth("porch") == {"on": True}
    assert events[0].data["entity_id"] == connected.entity("porch")
    number = await connected.press("light", "porch", on=False)
    await connected.until(lambda: connected.results(number) == ["taken", "done"])
    assert connected.truth("porch") == {"on": False}


async def test_thermostat(connected: Stage) -> None:
    """One temperature, or two when it keeps between two."""
    number = await connected.press("thermostat", "hallway", unit="°F", target=74)
    await connected.until(lambda: connected.results(number) == ["taken", "done"])
    assert connected.truth("hallway")["target"] == 74
    assert connected.truth("hallway")["mode"] == "cool"
    number = await connected.press("thermostat", "upstairs", unit="°F", low=66, high=79)
    await connected.until(lambda: connected.results(number) == ["taken", "done"])
    assert connected.truth("upstairs")["low"] == 66


async def test_close_the_water(connected: Stage) -> None:
    """The valve moves for two seconds and then confirms."""
    number = await connected.press("close_water", "water")
    await connected.until(lambda: connected.results(number) == ["taken"])
    await connected.pass_time(5, 1)
    assert connected.results(number) == ["taken", "done"]
    assert connected.truth("water") == {"position": "closed"}


@pytest.mark.parametrize(
    ("fault", "outcome"),
    [
        ("stuck", ["taken", "not_confirmed"]),
        ("refuse", ["taken", "failed"]),
        ("slow", ["taken", "done"]),
        ("silent", ["not_answering"]),
        ("guess", ["not_answering"]),
    ],
)
async def test_valve_in_trouble(
    connected: Stage, fault: str, outcome: list[str]
) -> None:
    """Closed is only what the valve itself reports as closed."""
    await connected.do(fault, "water")
    await connected.settle()
    number = await connected.press("close_water", "water")
    await connected.settle()
    await connected.pass_time(65)
    assert connected.results(number) == outcome


async def test_valve_stops_reporting_halfway(connected: Stage) -> None:
    """Home Assistant assuming "closed" is not the valve saying so."""
    number = await connected.press("close_water", "water")
    await connected.until(lambda: connected.results(number) == ["taken"])
    await connected.do("guess", "water")
    valve = connected.hass.config_entries.async_entries("made_up_house")[0]
    valve.runtime_data.happen("water", {"position": "open"})
    connected.hass.states.async_set(
        connected.entity("water"), "closed", {"assumed_state": True}
    )
    await connected.pass_time(65)
    assert connected.results(number) == ["taken", "not_confirmed"]


async def test_not_ticked_for_switching(connected: Stage) -> None:
    """The garden light can be seen and not switched."""
    number = await connected.press("light", "garden", on=False)
    await connected.until(lambda: connected.results(number) == ["not_ticked"])
    assert connected.truth("garden") == {"on": True}


@pytest.mark.parametrize("thing", [*NEVER, "garage", "gate", "shade", "kitchen_leak"])
async def test_never(connected: Stage, thing: str) -> None:
    """No kind of command moves any of these."""
    before = dict(connected.truth(thing))
    for kind, fields in (
        ("light", {"on": True}),
        ("close_water", {}),
        ("thermostat", {"unit": "°F", "target": 70}),
    ):
        number = await connected.press(kind, thing, **fields)
        await connected.settle()
        assert connected.results(number) == ["not_ticked"]
    assert connected.truth(thing) == before


async def test_opening_the_water(connected: Stage) -> None:
    """There is no such command, however it is written."""
    await connected.do("close", "water")
    device = connected.id("water")
    for content in (
        {"kind": "open_water"},
        {"kind": "close_water", "open": True},
        {"kind": "valve", "position": "open"},
        {"kind": "light", "on": True},
    ):
        command = payload(connected)
        for name in ("kind", "device", "on"):
            del command[name]
        command |= {"device": device, **content}
        assert await send(connected, command) in (["bad_command"], ["not_ticked"])
    assert connected.truth("water") == {"position": "closed"}


@pytest.mark.parametrize(
    ("thing", "fields", "reason"),
    [
        ("hallway", {"target": 90}, "limits"),
        ("hallway", {"target": 59}, "limits"),
        ("hallway", {"target": 82.5}, "limits"),
        ("upstairs", {"low": 50, "high": 75}, "limits"),
        ("upstairs", {"low": 80, "high": 70}, "limits"),
        ("hallway", {"target": 22, "unit": "°C"}, "unit"),
        ("hallway", {"low": 68, "high": 78}, "mode"),
        ("upstairs", {"target": 75}, "mode"),
        ("hallway", {"target": "75"}, "bad_command"),
        ("hallway", {"target": 75, "mode": "off"}, "bad_command"),
        ("hallway", {"target": True}, "bad_command"),
        ("hallway", {}, "bad_command"),
    ],
)
async def test_temperature_refused(
    connected: Stage, thing: str, fields: dict[str, Any], reason: str
) -> None:
    """Outside the limits of the house nothing happens."""
    before = dict(connected.truth(thing))
    number = await connected.press("thermostat", thing, **{"unit": "°F", **fields})
    await connected.settle()
    assert connected.results(number) == [reason]
    assert connected.truth(thing) == before


async def test_thermostat_is_off(connected: Stage) -> None:
    """A thermostat that somebody switched off stays off."""
    await connected.do("set", "hallway", mode="off")
    number = await connected.press("thermostat", "hallway", unit="°F", target=74)
    await connected.settle()
    assert connected.results(number) == ["mode"]


@pytest.mark.parametrize(
    ("age", "result"),
    [
        (29_000, ["taken", "done"]),
        (31_000, ["old"]),
        (3 * 24 * 3600_000, ["old"]),
        (-4_000, ["taken", "done"]),
        (-6_000, ["clock"]),
    ],
)
async def test_age(connected: Stage, age: int, result: list[str]) -> None:
    """After 30 seconds a command is worth nothing."""
    command = payload(connected, issued=connected.app.now() - age)
    assert await send(connected, command) == result
    assert connected.truth("porch") == {"on": result == ["taken", "done"]}


async def test_same_command_twice(connected: Stage) -> None:
    """The second one is refused, also after a restart of Home Assistant."""
    command = payload(connected)
    assert await send(connected, command) == ["taken", "done"]
    await connected.do("off", "porch")
    assert await send(connected, command) == ["taken", "done", "number"]
    assert connected.truth("porch") == {"on": False}
    await connected.restart()
    await connected.until(lambda: connected.app.is_line_open(connected.record))
    again = command | {"line": connected.record.line}
    assert (await send(connected, again))[-1] == "number"
    assert connected.truth("porch") == {"on": False}


async def test_other_line(connected: Stage) -> None:
    """A command that was made for an earlier line is dead."""
    command = payload(connected, line="AAAAAAAAAAAAAAAAAAAAAA")
    assert await send(connected, command) == ["line"]


async def test_other_house(connected: Stage) -> None:
    """A command for the neighbours, with a right signature."""
    command = payload(connected, house="h_somebody_else")
    assert await send(connected, command) == ["other_house"]


@pytest.mark.parametrize("spoiled", ["signature", "payload", "key", "all"])
async def test_wrong_signature(connected: Stage, spoiled: str) -> None:
    """Whoever does not have the key gets nothing done."""
    good = connected.app.seal(payload(connected))
    other = connected.app.seal(payload(connected, thing="living"))
    bad: Any = {**good, spoiled: other[spoiled]} if spoiled in good else None
    if spoiled == "key":
        bad = {**good, "key": "k2"}
    await connected.app.hand_over(connected.record, bad, 7, {}, [])
    await connected.settle()
    assert connected.results(None) == ["signature"] * 4
    assert connected.truth("porch") == {"on": False}
    assert connected.app.is_line_open(connected.record)


async def test_no_line_no_command(connected: Stage) -> None:
    """The office hears at once that the house is not there."""
    await connected.app.stop()
    assert await connected.press("light", "porch", on=True) is None


async def test_computer_slept(connected: Stage) -> None:
    """What was sent before the computer slept is not done when it wakes."""
    clock = connected.house.link.clock
    object.__setattr__(clock, "wall", clock.wall - 3600)
    line = connected.record.line
    assert await send(connected, payload(connected)) == ["line"]
    await connected.pass_time(10)
    assert connected.record.line != line
    assert await send(connected, payload(connected)) == ["taken", "done"]


async def test_second_line(connected: Stage) -> None:
    """The app closed the line: the house opens another one after half a minute."""
    async with connected.app._changed:
        connected.record.line = "another"
        connected.app._changed.notify_all()
    await connected.settle()
    assert connected.record.line == "another"
    await connected.pass_time(20)
    assert connected.record.line == "another"
    await connected.pass_time(15)
    assert connected.record.line != "another"
    assert await send(connected, payload(connected)) == ["taken", "done"]


async def test_never_twice_by_itself(connected: Stage, hass: HomeAssistant) -> None:
    """A lamp that does not react gets the command once."""
    calls = async_capture_events(hass, "call_service")
    await connected.do("stuck", "porch")
    number = await connected.press("light", "porch", on=True)
    await connected.pass_time(120)
    assert connected.results(number) == ["taken", "not_confirmed"]
    assert len([c for c in calls if c.data["domain"] == "light"]) == 1


async def test_became_something_else(connected: Stage) -> None:
    """A ticked light that turns out to belong to Hue is left alone."""
    entry = er.async_get(connected.hass).async_get(connected.key("porch"))
    dr.async_get(connected.hass).async_update_device(
        entry.device_id, manufacturer="Signify Netherlands B.V."
    )
    assert await send(connected, payload(connected)) == ["not_ticked"]
    assert connected.truth("porch") == {"on": False}
