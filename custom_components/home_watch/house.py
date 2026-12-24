"""The connection of this house: what is sent, and what is carried out."""

import asyncio
from collections import deque
from collections.abc import Callable
from contextlib import suppress
from datetime import datetime, timedelta
import logging
from pathlib import Path
import random
import sqlite3
import time
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_ADDRESS, __version__ as HA_VERSION
from homeassistant.core import (
    CALLBACK_TYPE,
    Event,
    EventStateChangedData,
    HomeAssistant,
    callback,
)
from homeassistant.helpers import entity_registry as er, issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import (
    async_track_state_change_event,
    async_track_time_interval,
)
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import STORAGE_DIR

from . import protocol
from .catalog import (
    NOT_ANSWERING,
    Reading,
    describe,
    device_id,
    differs,
    find,
    may_be_switched,
    reading_of,
)
from .commands import carry_out, check
from .const import (
    ADDON_VERSION,
    CONF_APP_KEY,
    CONF_HIGH,
    CONF_HOUSE,
    CONF_KEY_ID,
    CONF_LIMIT_UNIT,
    CONF_LOW,
    CONF_PRIVATE_KEY,
    CONF_SEE,
    CONF_SWITCH,
    DOMAIN,
    ISSUE_NOT_KNOWN,
    ISSUE_TOO_OLD,
)
from .link import (
    LINE_TIMEOUT,
    TIMEOUT,
    BadMessage,
    Clock,
    Ended,
    Link,
    LinkError,
    NotAccepted,
    SlowDown,
    TooLarge,
    Unreachable,
)
from .outbox import Outbox
from .protocol import Command, RefusedCommand

_LOGGER = logging.getLogger(__name__)

TICK = timedelta(seconds=5)
ALIVE_EVERY = 60
NOW_EVERY = 15 * 60
RETRY = (5, 10, 20, 40, 60)
RETRY_NOT_ACCEPTED = 3600
LATE_AFTER = 2 * 60 * 1000
EVENTS_AT_ONCE = 200
FLIPS = 20
FLIPS_WITHIN = 10 * 60
CLOSED_LINE_PAUSE = 30

type HomeWatchConfigEntry = ConfigEntry[House]


def outbox_path(hass: HomeAssistant, entry_id: str) -> Path:
    """Return the file with the waiting events of a connection."""
    return Path(hass.config.path(STORAGE_DIR, f"{DOMAIN}.{entry_id}.sqlite"))


def link_of(hass: HomeAssistant, data: dict[str, Any]) -> Link:
    """Return the calls to the app of a connection."""
    return Link(
        async_get_clientsession(hass),
        data[CONF_ADDRESS],
        data[CONF_PRIVATE_KEY],
        data[CONF_HOUSE],
    )


def _asked(hass: HomeAssistant) -> set[str]:
    """Return the connections that the app ended."""
    return hass.data.setdefault(f"{DOMAIN}_asked", set())


def take_asked(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Tell whether the app asked for this end, and forget it."""
    asked = entry.entry_id in _asked(hass)
    _asked(hass).discard(entry.entry_id)
    return asked


class Pause:
    """How long to wait before trying again."""

    def __init__(self) -> None:
        """Start without a reason to wait."""
        self._failures = 0
        self._until = 0.0

    def passed(self) -> bool:
        """Tell whether it is time to try."""
        return time.monotonic() >= self._until

    def left(self) -> float:
        """Return the seconds still to wait."""
        return max(0.0, self._until - time.monotonic())

    def reset(self) -> None:
        """Everything is well again."""
        self._failures = 0
        self._until = 0.0

    def after(self, err: LinkError) -> None:
        """Choose how long to wait after a failure."""
        if isinstance(err, SlowDown):
            seconds = err.seconds
        elif isinstance(err, (NotAccepted, Ended)):
            seconds = RETRY_NOT_ACCEPTED
        else:
            seconds = RETRY[min(self._failures, len(RETRY) - 1)]
            seconds *= random.uniform(0.8, 1.0)
        self._failures += 1
        self._until = time.monotonic() + seconds


class House:
    """One connection between this Home Assistant and the app."""

    def __init__(self, hass: HomeAssistant, entry: HomeWatchConfigEntry) -> None:
        """Read what was paired and ticked."""
        self.hass = hass
        self.entry = entry
        self.link = link_of(hass, entry.data)
        self.outbox = Outbox(outbox_path(hass, entry.entry_id))
        self.connected = False
        self._name = entry.data[CONF_HOUSE]
        self._see: dict[str, str] = entry.options.get(CONF_SEE, {})
        self._keys = {device_id(self._name, key): key for key in self._see}
        self._sent: dict[str, Reading] = {}
        self._since: dict[str, int] = {}
        self._flips: dict[str, deque[float]] = {}
        self._held: set[str] = set()
        self._fresh: list[dict[str, Any]] = []
        self._wake = asyncio.Event()
        self._again = asyncio.Event()
        self._begun = asyncio.Event()
        self._tasks: list[asyncio.Task[None]] = []
        self._pause = Pause()
        self._now_due = True
        self._next_now = 0.0
        self._next_alive = 0.0
        self._started = self.link.now()
        self._batch = EVENTS_AT_ONCE
        self._accepted_to = 0
        self._disk_failed = False
        self._entities: dict[str, str] = {}
        self._locks: dict[str, asyncio.Lock] = {}
        self._listeners: list[Callable[[], None]] = []
        self._stop_tracking: CALLBACK_TYPE | None = None

    async def async_start(self) -> None:
        """Begin when all devices of Home Assistant are there."""
        await self.hass.async_add_executor_job(self.outbox.open)
        entry = self.entry
        entry.async_on_unload(self._untrack)
        entry.async_on_unload(async_at_started(self.hass, self._begin))
        entry.async_on_unload(
            async_track_time_interval(
                self.hass, self._tick, TICK, name="Home Watch", cancel_on_shutdown=True
            )
        )
        entry.async_on_unload(
            self.hass.bus.async_listen(
                er.EVENT_ENTITY_REGISTRY_UPDATED, self._registry_changed
            )
        )
        self._tasks = [
            entry.async_create_background_task(
                self.hass, self._send_loop(), "Home Watch: send"
            ),
            entry.async_create_background_task(
                self.hass, self._line_loop(), "Home Watch: open line"
            ),
        ]
        entry.async_on_unload(self._async_stop)

    async def _async_stop(self) -> None:
        """Write down what is new and close the file."""
        for task in self._tasks:
            task.cancel()
        await asyncio.wait(self._tasks)
        await self._write_fresh()
        await self.hass.async_add_executor_job(self.outbox.close)

    @callback
    def listen(self, listener: Callable[[], None]) -> CALLBACK_TYPE:
        """Tell somebody when the connection changes."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener)

    # What the devices say

    @callback
    def _begin(self, _: HomeAssistant) -> None:
        """Look at every device once, then listen."""
        now = self.link.now()
        for key, kind in self._see.items():
            entity_id = find(self.hass, key)
            state = self.hass.states.get(entity_id) if entity_id else None
            self._sent[key] = reading_of(self.hass, key, kind)
            if state is None:
                self._since[key] = now
                continue
            in_attributes = kind in ("thermostat", "shade")
            changed = (
                state.last_updated_timestamp
                if in_attributes
                else state.last_changed_timestamp
            )
            self._since[key] = min(int(changed * 1000), now)
        self._track()
        self._begun.set()
        self._wake.set()

    @callback
    def _track(self) -> None:
        """Listen to the ticked devices and to nothing else."""
        self._untrack()
        self._entities = {
            entity_id: key for key in self._see if (entity_id := find(self.hass, key))
        }
        self._stop_tracking = async_track_state_change_event(
            self.hass, list(self._entities), self._state_changed
        )

    @callback
    def _untrack(self) -> None:
        """Stop listening."""
        if self._stop_tracking:
            self._stop_tracking()
            self._stop_tracking = None

    @callback
    def _registry_changed(self, event: Event[Any]) -> None:
        """Follow a device that got another name, or is gone."""
        if not self._begun.is_set():
            return
        data = event.data
        names = {data["entity_id"], data.get("old_entity_id")}
        if names.isdisjoint(self._entities) and data["action"] != "create":
            return
        self._track()
        for key in self._see:
            self._look_at(key)

    @callback
    def _state_changed(self, event: Event[EventStateChangedData]) -> None:
        """Look at a device that has something new."""
        self._look_at(self._entities[event.data["entity_id"]])

    @callback
    def _look_at(self, key: str, *, held: bool = False) -> None:
        """Send the state of a device when it is worth it."""
        kind = self._see[key]
        reading = reading_of(self.hass, key, kind)
        if not differs(kind, self._sent.get(key, NOT_ANSWERING), reading):
            return
        flips = self._flips.setdefault(key, deque(maxlen=FLIPS))
        now = time.monotonic()
        if not held and len(flips) == FLIPS and now - flips[0] < FLIPS_WITHIN:
            self._held.add(key)
            return
        flips.append(now)
        self._held.discard(key)
        self._sent[key] = reading
        self._since[key] = self.link.now()
        self._add(
            {
                "kind": "reading",
                "device": device_id(self._name, key),
                "answers": reading.answers,
                "value": reading.value,
            }
        )

    @callback
    def _add(self, event: dict[str, Any]) -> None:
        """Send an event as soon as possible."""
        self._fresh.append({"at": self.link.now(), **event})
        self._wake.set()

    # What is sent

    @callback
    def _tick(self, _: datetime) -> None:
        """Wake the sender when something is due."""
        now = time.monotonic()
        if self._pause.passed() and (
            self._now_due or now >= min(self._next_alive, self._next_now)
        ):
            self._wake.set()

    async def _send_loop(self) -> None:
        """Send whatever is due, one thing after the other."""
        await self._begun.wait()
        while True:
            await self._wake.wait()
            self._wake.clear()
            try:
                await self._write_fresh()
                if self._pause.passed():
                    await self._send_what_is_due()
            except LinkError as err:
                self._failed(err)
            except Exception:
                _LOGGER.exception("Unexpected error while sending; trying again")
                self._pause.after(Unreachable("unexpected"))

    async def _write_fresh(self) -> None:
        """Put new events on disk before anything can go wrong with them."""
        fresh, self._fresh = self._fresh, []
        try:
            if fresh:
                await self.hass.async_add_executor_job(self.outbox.add, fresh)
        except sqlite3.Error as err:
            # The disk is full or broken. Water must be reported all the same.
            self._fresh = (fresh + self._fresh)[-EVENTS_AT_ONCE:]
            self._now_due = True
            self._disk_trouble(err)
        else:
            if fresh:
                self._disk_failed = False

    @callback
    def _disk_trouble(self, err: sqlite3.Error) -> None:
        """Say once that nothing can be kept."""
        if not self._disk_failed:
            self._disk_failed = True
            _LOGGER.error("Cannot keep events on the disk: %s", err)

    async def _send_what_is_due(self) -> None:
        """Send the present first, then what happened before."""
        now = time.monotonic()
        if self._now_due or now >= self._next_now:
            await self._send_now()
        if now >= self._next_alive:
            for key in list(self._held):
                self._look_at(key, held=True)
            await self._send_alive()
        await self._send_events()

    async def _send_now(self) -> None:
        """Send everything that is ticked, as it is now."""
        devices = []
        may_switch = set(self.entry.options.get(CONF_SWITCH, []))
        limits = None
        for key, kind in self._see.items():
            reading = reading_of(self.hass, key, kind)
            if differs(kind, self._sent.get(key, NOT_ANSWERING), reading):
                self._look_at(key)
            entity_id = find(self.hass, key)
            switch = bool(
                key in may_switch
                and entity_id
                and (not reading.answers or may_be_switched(self.hass, entity_id))
            )
            if switch and kind == "thermostat":
                limits = self.limits
            devices.append(
                {
                    **describe(self.hass, self._name, key, kind),
                    "may_switch": switch,
                    "answers": reading.answers,
                    "since": self._since.get(key, self._started),
                    "value": reading.value,
                }
            )
        answer = await self.link.call(
            "now",
            {
                "taken_at": self.link.now(),
                "addon": ADDON_VERSION,
                "home_assistant": HA_VERSION,
                "limits": limits,
                "devices": devices,
            },
        )
        self._now_due = False
        self._next_now = time.monotonic() + NOW_EVERY
        await self._went_well(answer)

    @property
    def limits(self) -> dict[str, Any] | None:
        """Return the limits for thermostats set in the house."""
        options = self.entry.options
        if CONF_LOW not in options:
            return None
        return {
            "low": options[CONF_LOW],
            "high": options[CONF_HIGH],
            "unit": options[CONF_LIMIT_UNIT],
        }

    async def _send_alive(self) -> None:
        """Send the sign of life."""
        waiting, oldest = await self.hass.async_add_executor_job(self.outbox.waiting)
        self._next_alive = time.monotonic() + ALIVE_EVERY
        await self._went_well(
            await self.link.call(
                "alive",
                {"waiting": waiting, "oldest": oldest, "running_since": self._started},
            )
        )

    async def _send_events(self) -> None:
        """Send the waiting events, oldest first."""
        run = self.hass.async_add_executor_job
        if dropped := await run(self.outbox.drop_old, self.link.now()):
            _LOGGER.warning("%s events were too old and are gone", dropped)
        while events := await run(self.outbox.first, self._batch):
            now = self.link.now()
            for event in events:
                if now - event["at"] > LATE_AFTER:
                    event["late"] = True
            lost = await run(self.outbox.lost)
            try:
                answer = await self.link.call(
                    "events", {"events": events, "lost": lost}
                )
            except TooLarge, BadMessage:
                if len(events) == 1:
                    _LOGGER.warning("The app cannot use event %s", events[0]["seq"])
                    await run(self.outbox.drop, events[0]["seq"])
                self._batch = max(1, len(events) // 2)
                continue
            self._batch = min(EVENTS_AT_ONCE, self._batch * 2)
            await run(self.outbox.lost_reported, lost)
            await self._went_well(answer)
            if self._accepted_to < events[0]["seq"]:
                raise Unreachable("the app did not take the events")

    async def _went_well(self, answer: dict[str, Any]) -> None:
        """Take over what an answer says."""
        run = self.hass.async_add_executor_job
        accepted_to = answer.get("accepted_to")
        self._accepted_to = accepted_to if type(accepted_to) is int else 0
        try:
            if await run(self.outbox.continue_above, self._accepted_to):
                _LOGGER.info(
                    "Continuing above event %s, as the app has it", accepted_to
                )
            else:
                await run(self.outbox.settle, self._accepted_to)
        except sqlite3.Error as err:
            self._disk_trouble(err)
        self._hear_send_now(answer)
        self._pause.reset()
        for issue in (ISSUE_NOT_KNOWN, ISSUE_TOO_OLD):
            ir.async_delete_issue(self.hass, DOMAIN, issue)
        self._again.set()
        self._set_connected(True)

    @callback
    def _hear_send_now(self, answer: dict[str, Any]) -> None:
        """Send everything once more when an answer asks for it."""
        if answer.get("send_now"):
            self._now_due = True
            self._wake.set()

    @callback
    def _failed(self, err: LinkError) -> None:
        """Wait before trying again, and say so when somebody has to act."""
        self._pause.after(err)
        self._now_due = True
        self._next_alive = 0.0
        self._set_connected(False)
        self._explain(err)

    @callback
    def _explain(self, err: LinkError) -> None:
        """Show a notice for what does not get better by itself."""
        if isinstance(err, Ended):
            if self._proves_end(err):
                self._end()
                return
        elif not isinstance(err, NotAccepted):
            _LOGGER.debug("The app cannot be reached: %s", err)
            return
        reason = err.reason if isinstance(err, NotAccepted) else "ended"
        too_old = reason in ("old_addon", "old_home_assistant")
        ir.async_create_issue(
            self.hass,
            DOMAIN,
            ISSUE_TOO_OLD if too_old else ISSUE_NOT_KNOWN,
            is_fixable=False,
            severity=ir.IssueSeverity.ERROR,
            translation_key=ISSUE_TOO_OLD if too_old else ISSUE_NOT_KNOWN,
            translation_placeholders={"reason": reason},
        )

    @callback
    def _set_connected(self, connected: bool) -> None:
        """Tell the entity in Home Assistant."""
        if connected == self.connected:
            return
        self.connected = connected
        _LOGGER.info("%s to the app", "Connected" if connected else "No connection")
        for listener in list(self._listeners):
            listener()

    # What the app asks for

    async def _line_loop(self) -> None:
        """Keep a line open on which the app can hand over commands."""
        await self._begun.wait()
        pause = Pause()
        while True:
            try:
                await self._keep_line_open(pause)
            except LinkError as err:
                pause.after(err)
                self._explain(err)
            except Exception:
                _LOGGER.exception("Unexpected error on the open line; trying again")
                pause.after(Unreachable("unexpected"))
            if not (seconds := pause.left()):
                await asyncio.sleep(CLOSED_LINE_PAUSE)
                continue
            # When sending works again, the line does not have to wait either.
            self._again.clear()
            with suppress(TimeoutError):
                async with asyncio.timeout(seconds):
                    await self._again.wait()

    async def _keep_line_open(self, pause: Pause) -> None:
        """Open a line and wait for commands until something goes wrong."""
        run = self.hass.async_add_executor_job
        line = protocol.new_once()
        await self._ask(line, await run(self.outbox.last_number), first=True)
        if (clock := self.link.clock) is None:
            raise Unreachable("the app did not say what time it is")
        pause.reset()
        if not self.connected:
            # The way is free again: do not wait for the next try.
            self._pause.reset()
            self._wake.set()
        while True:
            asked = time.monotonic()
            answer = await self._ask(line, await run(self.outbox.last_number))
            jumped = clock.jumped()
            for envelope in answer.get("commands") or []:
                await self._take(envelope, None if jumped else line, clock)
            if jumped:
                raise Unreachable("this computer slept, or its clock was set")
            if answer.get("line_closed"):
                return
            if not answer.get("commands") and time.monotonic() - asked < 1:
                await asyncio.sleep(1)

    async def _ask(
        self, line: str, last_number: int, *, first: bool = False
    ) -> dict[str, Any]:
        """Ask for commands."""
        answer = await self.link.call(
            "line",
            {"line": line, "open": first, "last_number": last_number},
            patience=TIMEOUT if first else LINE_TIMEOUT,
            learn_clock=first,
        )
        self._hear_send_now(answer)
        return answer

    async def _checked(self, envelope: Any, line: str | None, clock: Clock) -> Command:
        """Return a command that is real, ours, new and readable, or refuse."""
        data = self.entry.data
        command = protocol.open_command(
            envelope, data[CONF_KEY_ID], data[CONF_APP_KEY], self._name
        )
        if command.line != line:
            raise RefusedCommand("line", command.number, command.device)
        # The number is on disk before anything is done with the command.
        if command.kind != "end" and not await self.hass.async_add_executor_job(
            self.outbox.take_number, command.number
        ):
            raise RefusedCommand("number", command.number, command.device)
        protocol.check_age(command, clock.now())
        protocol.check_fields(command)
        return command

    async def _take(self, envelope: Any, line: str | None, clock: Clock) -> None:
        """Check a command and start carrying it out."""
        try:
            command = await self._checked(envelope, line, clock)
        except RefusedCommand as err:
            self._refused(err)
            return
        if command.kind == "end":
            self._end()
            return
        self.entry.async_create_background_task(
            self.hass, self._carry_out(command, clock), "Home Watch: command"
        )

    async def _carry_out(self, command: Command, clock: Clock) -> None:
        """Carry out a command, once, and report what became of it."""
        key = self._keys.get(command.device)
        ticked = key in self.entry.options.get(CONF_SWITCH, [])
        lock = self._locks.setdefault(command.device, asyncio.Lock())
        try:
            async with lock:
                protocol.check_age(command, clock.now())
                action = check(
                    self.hass,
                    command,
                    find(self.hass, key) if ticked else None,
                    self._see[key] if ticked else None,
                    self.limits,
                )
                self._result(command, "taken")
                _LOGGER.info(
                    "The app asked for %s on %s", command.kind, action.entity_id
                )
                outcome = await carry_out(self.hass, action)
        except RefusedCommand as err:
            self._refused(err)
            return
        self._result(command, outcome)

    @callback
    def _result(self, command: Command, outcome: str) -> None:
        """Report what became of a command."""
        self._add(
            {
                "kind": "result",
                "number": command.number,
                "device": command.device,
                "outcome": outcome,
                "reason": None,
            }
        )

    @callback
    def _refused(self, err: RefusedCommand) -> None:
        """Report a command that was not carried out."""
        _LOGGER.warning("A command was refused: %s", err.reason)
        self._add(
            {
                "kind": "result",
                "number": err.number,
                "device": err.device,
                "outcome": "refused",
                "reason": err.reason,
            }
        )

    # The end

    def _proves_end(self, err: Ended) -> bool:
        """Tell whether the app may end the connection with this answer."""
        data = self.entry.data
        try:
            command = protocol.open_command(
                err.envelope, data[CONF_KEY_ID], data[CONF_APP_KEY], self._name
            )
            protocol.check_fields(command)
        except RefusedCommand:
            return False
        return command.kind == "end" and command.line == err.once

    @callback
    def _end(self) -> None:
        """Delete the key and everything else, because the app ended it."""
        if self.entry.entry_id in _asked(self.hass):
            return
        _asked(self.hass).add(self.entry.entry_id)
        persistent_notification.async_create(
            self.hass,
            f"The connection of {self.entry.title} was ended. This house no longer "
            "sends anything, and its key is deleted.",
            "Home Watch",
            f"{DOMAIN}_ended",
        )
        self.hass.async_create_task(
            self.hass.config_entries.async_remove(self.entry.entry_id)
        )
