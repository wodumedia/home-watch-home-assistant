"""Calls to the app. The house calls, the app only answers."""

import asyncio
from dataclasses import dataclass
from http import HTTPStatus
import json
import time
from typing import Any

import aiohttp
from yarl import URL

from . import protocol

TIMEOUT = 20
LINE_TIMEOUT = 40
LOOPBACK = {"localhost", "127.0.0.1", "::1"}


class LinkError(Exception):
    """A call that did not go well."""


class Unreachable(LinkError):
    """No internet, or the app is down."""


class SlowDown(LinkError):
    """The app asks to wait."""

    def __init__(self, seconds: float) -> None:
        """Remember how long."""
        super().__init__("slow_down")
        self.seconds = seconds


class NotAccepted(LinkError):
    """The app does not accept this house or this version."""

    def __init__(self, reason: str) -> None:
        """Remember why."""
        super().__init__(reason)
        self.reason = reason


class Ended(LinkError):
    """The app says the connection was ended, and proves it with a command."""

    def __init__(self, envelope: Any, once: str) -> None:
        """Keep the proof."""
        super().__init__("ended")
        self.envelope = envelope
        self.once = once


class BadMessage(LinkError):
    """The app could not read what was sent."""


class TooLarge(LinkError):
    """The app wants less at once."""


def clean_address(text: str) -> str | None:
    """Return the address of the app, or None when it cannot be one."""
    text = text.strip()
    if "://" not in text:
        text = f"https://{text}"
    try:
        url = URL(text)
    except ValueError:
        return None
    if not url.host or url.user or url.password or url.query_string or url.fragment:
        return None
    if url.scheme != "https" and not (url.scheme == "http" and url.host in LOOPBACK):
        return None
    if url.path not in ("", "/"):
        return None
    return str(url.origin())


@dataclass(frozen=True, slots=True)
class Clock:
    """The app's clock at one moment, counted on without jumps."""

    app: float
    steady: float
    wall: float

    def now(self) -> int:
        """Return the time by the app's clock."""
        return int(self.app + (time.monotonic() - self.steady) * 1000)

    def jumped(self) -> bool:
        """Tell whether this computer slept, or got another time.

        The steady clock stands still while a computer sleeps, so what was
        sent before would look fresh after it.
        """
        steady = time.monotonic() - self.steady
        return abs(time.time() - self.wall - steady) > 2


class Link:
    """Signed calls to one app."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        address: str,
        private_key: str,
        house: str = protocol.NO_HOUSE,
    ) -> None:
        """Remember who calls, and where."""
        self._session = session
        self._address = address
        self._private_key = private_key
        self.house = house
        self.clock: Clock | None = None

    def now(self) -> int:
        """Return the time by the app's clock, or by our own until we know it."""
        return self.clock.now() if self.clock else int(time.time() * 1000)

    def _learn_clock(self, answer: Any, sent: float) -> None:
        """Compare the clocks: the answer was made halfway."""
        there = answer.get("now") if isinstance(answer, dict) else None
        if type(there) is int:
            half = (time.monotonic() - sent) / 2
            self.clock = Clock(there, sent + half, time.time() - half)

    async def call(
        self,
        name: str,
        body: dict[str, Any],
        *,
        patience: float = TIMEOUT,
        learn_clock: bool = False,
    ) -> dict[str, Any]:
        """Send something and return the answer."""
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
        again = {"clock", "used_before"}
        while True:
            once = protocol.new_once()
            sent = time.monotonic()
            status, headers, answer = await self._post(name, raw, once, patience)
            if status == HTTPStatus.OK:
                if not isinstance(answer, dict):
                    raise Unreachable("the answer is not one of the app")
                if learn_clock:
                    self._learn_clock(answer, sent)
                return answer
            error = answer.get("error") if isinstance(answer, dict) else None
            if status == HTTPStatus.UNAUTHORIZED and error in again:
                again.discard(error)
                if error == "clock":
                    self._learn_clock(answer, sent)
                continue
            self._raise(status, headers, error, answer, once)

    async def _post(
        self, name: str, raw: bytes, once: str, patience: float
    ) -> tuple[int, Any, Any]:
        """Make one request."""
        path = protocol.PATH + name
        try:
            async with (
                asyncio.timeout(patience),
                self._session.post(
                    URL(self._address + path),
                    data=raw,
                    headers=protocol.signed_headers(
                        self._private_key, path, self.house, self.now(), once, raw
                    ),
                    allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=patience),
                ) as response,
            ):
                text = await response.read()
                try:
                    answer = json.loads(text)
                except ValueError:
                    answer = None
                return response.status, response.headers, answer
        except (aiohttp.ClientError, TimeoutError, OSError) as err:
            raise Unreachable(type(err).__name__) from err

    @staticmethod
    def _raise(
        status: int, headers: Any, error: str | None, answer: Any, once: str
    ) -> None:
        """Say what went wrong."""
        if status == HTTPStatus.GONE and error == "ended":
            raise Ended(answer.get("command"), once)
        if status == HTTPStatus.TOO_MANY_REQUESTS:
            try:
                seconds = float(headers.get("Retry-After", 60))
            except ValueError:
                seconds = 60
            raise SlowDown(min(max(seconds, 1), 3600))
        if status == HTTPStatus.REQUEST_ENTITY_TOO_LARGE:
            raise TooLarge
        if status == HTTPStatus.BAD_REQUEST and error == "bad_message":
            raise BadMessage
        if error and status in (
            HTTPStatus.UNAUTHORIZED,
            HTTPStatus.FORBIDDEN,
            HTTPStatus.CONFLICT,
        ):
            raise NotAccepted(error)
        raise Unreachable(f"answer {status}")
