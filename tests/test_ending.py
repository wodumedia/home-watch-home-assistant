"""The end of a connection, and what can be seen of the add-on in the house."""

import asyncio
import json
from pathlib import Path
import time
from typing import Any
from unittest.mock import patch

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
import pytest
from pytest_homeassistant.common import async_fire_time_changed

from custom_components.home_watch.const import DOMAIN
from custom_components.home_watch.diagnostics import async_get_config_entry_diagnostics
from custom_components.home_watch.logbook import async_describe_events

from .conftest import Stage


def left_over(hass: HomeAssistant) -> list[str]:
    """Return the add-on's own files."""
    return [p.name for p in Path(hass.config.path(".storage")).glob(f"{DOMAIN}.*")]


async def gone(stage: Stage) -> None:
    """Wait until the connection is no longer there."""
    await stage.until(lambda: not stage.hass.config_entries.async_entries(DOMAIN))
    await stage.hass.async_block_till_done()


async def test_removed_in_the_house(connected: Stage) -> None:
    """Whoever lives there can end it at any time, without asking the app."""
    record = connected.record
    assert left_over(connected.hass)
    await connected.hass.config_entries.async_remove(connected.entry.entry_id)
    assert record.ended == "removed"
    assert not record.devices
    assert not left_over(connected.hass)


async def test_removed_without_internet(connected: Stage) -> None:
    """It ends in the house all the same."""
    record = connected.record
    await connected.app.stop()
    await connected.hass.config_entries.async_remove(connected.entry.entry_id)
    assert record.ended is None
    assert not left_over(connected.hass)


async def test_removed_while_nothing_answers(connected: Stage) -> None:
    """An app that hangs does not hold up the person who removes it."""

    async def hang(*_: Any, **__: Any) -> None:
        await asyncio.Event().wait()

    with (
        patch("custom_components.home_watch.GOODBYE_TIMEOUT", 0.01),
        patch("custom_components.home_watch.link.Link.call", hang),
    ):
        removing = connected.hass.async_create_task(
            connected.hass.config_entries.async_remove(connected.entry.entry_id)
        )
        for _ in range(200):
            connected.freezer.tick(1)
            async_fire_time_changed(connected.hass)
            await connected.hass.loop.run_in_executor(None, time.sleep, 0.001)
        assert removing.done()
    assert not left_over(connected.hass)


async def test_office_ends_it(connected: Stage) -> None:
    """With an open line it ends at once, and the house says so."""
    record = connected.record
    notes = persistent_notification._async_get_or_create_notifications(connected.hass)
    await connected.app.press(record, "end")
    await gone(connected)
    assert record.ended == "asked"
    assert not left_over(connected.hass)
    assert f"{DOMAIN}_ended" in notes


async def test_office_ends_it_offline(connected: Stage) -> None:
    """The house was away. It hears it when it comes back, with proof."""
    record = connected.record
    await connected.app.stop()
    connected.app.end(record)
    await connected.pass_time(3600, 60)
    assert connected.entry.state is ConfigEntryState.LOADED
    await connected.app.start()
    connected.freezer.tick(70)
    async_fire_time_changed(connected.hass)
    await gone(connected)
    assert record.ended == "asked"
    assert not left_over(connected.hass)


@pytest.mark.parametrize("proof", ["none", "old", "neighbour", "light"])
async def test_end_without_proof(connected: Stage, proof: str) -> None:
    """A mistake in the app does not disconnect a house."""
    record = connected.record
    payload = {
        "house": record.id if proof != "neighbour" else "h_somebody_else",
        "line": record.line,
        "number": 99,
        "issued": connected.app.now(),
        "kind": "end" if proof != "light" else "light",
    }
    command = None if proof == "none" else connected.app.seal(payload)
    answer = (410, {}, {"error": "ended", "now": 1, "command": command})

    async def ended(*_: Any) -> tuple[int, dict[str, str], dict[str, Any]]:
        return answer

    with patch("custom_components.home_watch.link.Link._post", ended):
        await connected.do("open", "garage")
        await connected.pass_time(120)
        assert connected.entry.state is ConfigEntryState.LOADED
        assert ir.async_get(connected.hass).async_get_issue(DOMAIN, "not_known")
    await connected.pass_time(3700, 60)
    assert connected.readings("garage")
    assert not ir.async_get(connected.hass).async_get_issue(DOMAIN, "not_known")


async def test_new_pairing_is_a_new_house(connected: Stage) -> None:
    """After an end nothing of the old connection can be recognised."""
    old = connected.record
    ids = set(old.devices)
    await connected.hass.config_entries.async_remove(connected.entry.entry_id)
    await connected.connect()
    assert connected.record.id != old.id
    assert connected.record.public_key != old.public_key
    assert not ids & set(connected.record.devices)


async def test_diagnostics(connected: Stage) -> None:
    """A file that people send to strangers has counts only."""
    await connected.do("leak", "kitchen_leak")
    await connected.settle()
    found = await async_get_config_entry_diagnostics(connected.hass, connected.entry)
    assert found["connected"] is True
    assert found["may_see"]["water"] == 3
    assert found["may_switch"] == {"light": 2, "thermostat": 2, "valve": 1}
    text = json.dumps(found).casefold()
    data = connected.entry.data
    secrets = [str(value).casefold() for value in data.values()]
    secrets += ["kitchen", "porch", "lakeside", "example", "127.0.0.1"]
    assert not [secret for secret in secrets if secret in text]


async def test_connection_can_be_seen(connected: Stage) -> None:
    """Home Assistant shows whether the app is reached."""
    states = connected.hass.states
    (name,) = [
        state.entity_id
        for state in states.async_all("binary_sensor")
        if "home_watch" in state.entity_id
    ]
    assert states.get(name).state == "on"
    await connected.app.stop()
    await connected.pass_time(70)
    assert states.get(name).state == "off"


async def test_activity_list(connected: Stage) -> None:
    """Every command can be found in the activity list."""
    found: dict[str, Any] = {}

    def describe(domain: str, event: str, how: Any) -> None:
        found[event] = how

    async_describe_events(connected.hass, describe)
    seen: list[Any] = []
    connected.hass.bus.async_listen("home_watch_command", seen.append)
    await connected.press("light", "porch", on=True)
    await connected.press("close_water", "water")
    await connected.press("thermostat", "hallway", unit="°F", target=75)
    await connected.pass_time(5, 1)
    said = [found["home_watch_command"](event) for event in seen]
    assert {text["message"] for text in said} == {
        "switched it on",
        "closed the water",
        "set the temperature",
    }
    assert all(text["name"] == "Home Watch" for text in said)


async def test_log_has_no_secrets(
    connected: Stage, caplog: pytest.LogCaptureFixture
) -> None:
    """Nothing that is written down helps anybody else."""
    await connected.press("light", "porch", on=True)
    connected.app.always = (401, "bad_signature")
    await connected.pass_time(130)
    ours = "\n".join(
        record.getMessage() for record in caplog.records if DOMAIN in record.name
    )
    for name in ("private_key", "app_key", "house"):
        assert connected.entry.data[name] not in ours
