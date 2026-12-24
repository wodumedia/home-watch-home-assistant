"""The only four things the app can ask for. "End" is in house.py."""

import asyncio
from collections.abc import Callable
from dataclasses import dataclass
import logging
from typing import Any

from homeassistant.core import (
    Context,
    Event,
    EventStateChangedData,
    HomeAssistant,
    State,
    callback,
)
from homeassistant.helpers.event import async_track_state_change_event

from .catalog import kind_of, may_be_switched, read
from .const import EVENT_COMMAND
from .protocol import Command, RefusedCommand

_LOGGER = logging.getLogger(__name__)

WAIT = {"light": 15, "thermostat": 30, "close_water": 60}
KIND_FOR = {"light": "light", "thermostat": "thermostat", "close_water": "valve"}


@dataclass(frozen=True, slots=True)
class Action:
    """What Home Assistant is asked to do, and how to see that it was done."""

    entity_id: str
    domain: str
    service: str
    data: dict[str, Any]
    done: Callable[[State], bool]
    wait: int


def check(
    hass: HomeAssistant,
    command: Command,
    entity_id: str | None,
    ticked_kind: str | None,
    limits: dict[str, Any] | None,
) -> Action:
    """Return what to do, or refuse. `ticked_kind` is None when it is not ticked."""

    def refuse(reason: str) -> RefusedCommand:
        return RefusedCommand(reason, command.number, command.device)

    kind = KIND_FOR[command.kind]
    state = hass.states.get(entity_id) if entity_id else None
    if ticked_kind != kind:
        raise refuse("not_ticked")
    if entity_id is None or state is None:
        raise refuse("not_answering")
    if kind_of(hass, entity_id) != kind or not may_be_switched(hass, entity_id):
        raise refuse("not_ticked")
    if not read(hass, state, kind).answers:
        raise refuse("not_answering")

    wait = WAIT[command.kind]
    if command.kind == "light":
        on = command.fields["on"]
        return Action(
            entity_id,
            state.domain,
            "turn_on" if on else "turn_off",
            {},
            lambda new: new.state == ("on" if on else "off"),
            wait,
        )
    if command.kind == "close_water":
        return Action(
            entity_id,
            "valve",
            "close_valve",
            {},
            lambda new: new.state == "closed",
            wait,
        )

    fields = command.fields
    unit = hass.config.units.temperature_unit
    if limits is None:
        raise refuse("limits")
    if fields["unit"] != unit or limits["unit"] != unit:
        raise refuse("unit")
    wants_two = "target" not in fields
    has_two = state.attributes.get("target_temp_low") is not None
    if state.state == "off" or wants_two != has_two:
        raise refuse("mode")
    wanted = (
        {"target_temp_low": fields["low"], "target_temp_high": fields["high"]}
        if wants_two
        else {"temperature": fields["target"]}
    )
    if not all(limits["low"] <= t <= limits["high"] for t in wanted.values()):
        raise refuse("limits")
    if wants_two and fields["low"] >= fields["high"]:
        raise refuse("limits")
    return Action(
        entity_id,
        "climate",
        "set_temperature",
        wanted,
        lambda new: all(
            isinstance(new.attributes.get(name), (int, float))
            and abs(new.attributes[name] - value) <= 0.5
            for name, value in wanted.items()
        ),
        wait,
    )


async def carry_out(hass: HomeAssistant, action: Action) -> str:
    """Ask Home Assistant once, and wait for the device itself to confirm."""
    confirmed = asyncio.Event()

    def is_done(state: State | None) -> bool:
        return (
            state is not None
            and not state.attributes.get("assumed_state")
            and action.done(state)
        )

    @callback
    def changed(event: Event[EventStateChangedData]) -> None:
        if is_done(event.data["new_state"]):
            confirmed.set()

    stop = async_track_state_change_event(hass, [action.entity_id], changed)
    context = Context()
    hass.bus.async_fire(
        EVENT_COMMAND,
        {
            "entity_id": action.entity_id,
            "service": f"{action.domain}.{action.service}",
            **action.data,
        },
        context=context,
    )
    call = hass.async_create_task(
        hass.services.async_call(
            action.domain,
            action.service,
            {"entity_id": action.entity_id, **action.data},
            blocking=True,
            context=context,
        ),
        "Home Watch: tell the device",
    )
    limit = asyncio.timeout(action.wait)
    try:
        async with limit:
            # Out of patience is no reason to stop a valve halfway.
            await asyncio.shield(call)
            if not is_done(hass.states.get(action.entity_id)):
                await confirmed.wait()
    except Exception as err:  # noqa: BLE001 - whatever a device's code raises
        if limit.expired():
            now = is_done(hass.states.get(action.entity_id))
            return "done" if now else "not_confirmed"
        _LOGGER.warning("Home Assistant could not do it: %s", err)
        return "failed"
    finally:
        stop()
    return "done"
