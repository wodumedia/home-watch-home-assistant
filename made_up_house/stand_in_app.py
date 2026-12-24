"""A small stand-in for the Home Watch app.

Written from PROTOCOL.md and from nothing else: it shares no code with the
add-on, so a mistake in one of them shows. It keeps everything in memory and
has no screens. It can also misbehave on purpose.
"""

import asyncio
import base64
from collections import deque
import contextlib
import copy
from dataclasses import dataclass, field
import hashlib
import json
import secrets
import time
from typing import Any

from aiohttp import web
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
FIVE_MINUTES = 5 * 60 * 1000
CODE_LASTS = 10 * 60 * 1000
ONCE_LASTS = 11 * 60 * 1000
WAIT_FOR_COMMAND = 25
LINE_OPEN_AFTER = 10 * 1000
MAX_BODY = 256 * 1024


def to_text(data: bytes) -> str:
    """Write bytes as base64url without padding."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def to_bytes(text: str) -> bytes:
    """Read base64url without padding."""
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


class Refusal(Exception):
    """An answer that is not 200."""

    def __init__(self, status: int, error: str, **more: Any) -> None:
        """Remember the answer."""
        super().__init__(error)
        self.status = status
        self.body = {"error": error, **more}


@dataclass
class Code:
    """A pairing code that was given out."""

    home: str
    until: int
    public_key: str | None = None
    answer: dict[str, Any] | None = None


@dataclass
class HouseRecord:
    """What the app knows about one house."""

    id: str
    public_key: str
    home: str
    paired_at: int
    last_seen: int
    accepted_to: int = 0
    last_number: int = 0
    now: dict[str, Any] | None = None
    devices: dict[str, dict[str, Any]] = field(default_factory=dict)
    events: list[dict[str, Any]] = field(default_factory=list)
    lost: int = 0
    alerts: list[dict[str, Any]] = field(default_factory=list)
    ask_for_now: bool = False
    ended: str | None = None
    once: dict[str, int] = field(default_factory=dict)
    line: str | None = None
    line_until: int = 0
    waiting: int = 0
    commands: list[dict[str, str]] = field(default_factory=list)


class StandInApp:
    """The app, as far as a house can tell."""

    def __init__(self, company: str = "Example Home Watch") -> None:
        """Start without houses."""
        self.company = company
        self.houses: dict[str, HouseRecord] = {}
        self.requests: deque[tuple[str, int, dict[str, Any] | None]] = deque(
            maxlen=5000
        )
        self.served = 0
        self.busy = 0
        self._codes: dict[str, Code] = {}
        self._key_id = "k1"
        self._key = Ed25519PrivateKey.generate()
        self._changed = asyncio.Condition()
        self._runner: web.AppRunner | None = None
        self.port = 0
        # Ways to misbehave.
        self.clock_wrong_by = 0
        self.always: tuple[int, str] | None = None
        self.lose_answers_to: dict[str, int] = {}
        self.bad_seqs: set[int] = set()
        self.largest_batch = 200
        self.turned_away: str | None = None

    # Being on the network

    async def start(self, port: int = 0) -> None:
        """Listen, on this computer only."""
        app = web.Application(client_max_size=MAX_BODY)
        app.router.add_post("/houses/v1/{name}", self._answer)
        self._runner = web.AppRunner(app, access_log=None, shutdown_timeout=0.1)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", port or self.port)
        await site.start()
        self.port = self._runner.addresses[0][1]

    async def stop(self) -> None:
        """Be gone, as with no internet. Everything known stays."""
        if self._runner:
            runner, self._runner = self._runner, None
            async with self._changed:
                self._changed.notify_all()
            await runner.cleanup()
        for house in self.houses.values():
            house.waiting = 0
            house.line_until = 0

    @property
    def address(self) -> str:
        """Return where a house can reach this app."""
        return f"http://127.0.0.1:{self.port}"

    def now(self) -> int:
        """Return the time by this app's clock."""
        return int(time.time() * 1000) + self.clock_wrong_by

    # What the office does

    def make_code(self, home: str = "Lakeside cottage") -> str:
        """Return a code for one house, as the office would see it."""
        code = "".join(secrets.choice(ALPHABET) for _ in range(8))
        self._codes[_hash(code)] = Code(home, self.now() + CODE_LASTS)
        return f"{code[:4]}-{code[4:]}"

    def is_line_open(self, house: HouseRecord) -> bool:
        """Tell whether a command would arrive now."""
        return house.waiting > 0 or self.now() < house.line_until

    async def press(self, house: HouseRecord, kind: str, **fields: Any) -> int | None:
        """Send a command. Without an open line there is none."""
        if not self.is_line_open(house):
            return None
        house.last_number += 1
        payload = {
            "house": house.id,
            "line": house.line,
            "number": house.last_number,
            "issued": self.now(),
            "kind": kind,
            **fields,
        }
        await self.hand_over(house, self.seal(payload))
        return house.last_number

    async def hand_over(self, house: HouseRecord, *envelopes: Any) -> None:
        """Put commands on the open line, whatever they are."""
        async with self._changed:
            house.commands.extend(envelopes)
            self._changed.notify_all()

    def seal(self, payload: dict[str, Any]) -> dict[str, str]:
        """Sign a command."""
        text = to_text(json.dumps(payload, ensure_ascii=False).encode())
        signature = self._key.sign(f"HW1-command\n{text}".encode())
        return {"key": self._key_id, "payload": text, "signature": to_text(signature)}

    def result_of(self, house: HouseRecord, number: int | None) -> list[str]:
        """Return what became of a command, for example taken, done."""
        return [
            event["reason"] or event["outcome"]
            for event in house.events
            if event["kind"] == "result" and event["number"] == number
        ]

    def end(self, house: HouseRecord) -> None:
        """End the connection of a house that is offline."""
        house.ended = "office"

    def copy(self) -> dict[str, HouseRecord]:
        """Make a backup."""
        return copy.deepcopy(self.houses)

    def put_back(self, backup: dict[str, HouseRecord]) -> None:
        """Restore a backup, and ask every house how it is now."""
        self.houses = copy.deepcopy(backup)
        for house in self.houses.values():
            house.ask_for_now = True

    # Answering

    async def _answer(self, request: web.Request) -> web.StreamResponse:
        """Answer one request."""
        name = request.match_info["name"]
        body: dict[str, Any] | None = None
        self.busy += 1
        try:
            if self.always:
                raise Refusal(*self.always)
            raw = await self._read(request)
            house = self._check(request, raw)
            try:
                body = json.loads(raw)
            except ValueError as err:
                raise Refusal(400, "bad_message") from err
            if not isinstance(body, dict):
                raise Refusal(400, "bad_message")
            handler = getattr(self, f"_on_{name}", None)
            if handler is None:
                raise Refusal(404, "not_found")
            answer = await handler(house, body, request)
            status = 200
        except Refusal as err:
            answer, status = err.body, err.status
        finally:
            self.busy -= 1
        self.served += 1
        self.requests.append((name, status, body))
        if self.lose_answers_to.get(name, 0) > 0:
            self.lose_answers_to[name] -= 1
            if request.transport:
                request.transport.abort()
        headers = {"Retry-After": "120"} if status == 429 else None
        return web.json_response(
            {"now": self.now(), **answer}, status=status, headers=headers
        )

    async def _read(self, request: web.Request) -> bytes:
        """Read the body."""
        try:
            return await request.read()
        except web.HTTPRequestEntityTooLarge as err:
            raise Refusal(413, "too_large") from err

    def _check(self, request: web.Request, raw: bytes) -> HouseRecord | None:
        """Check who calls, in the order of the contract."""
        headers = request.headers
        house_id = headers.get("Home-Watch-House", "")
        once = headers.get("Home-Watch-Once", "")
        if headers.get("Home-Watch-Version") != "1":
            raise Refusal(400, "bad_message")
        house = None
        if request.match_info["name"] == "pair":
            try:
                public_key = str(json.loads(raw)["public_key"])
            except (ValueError, KeyError, TypeError) as err:
                raise Refusal(400, "bad_message") from err
        else:
            house = self.houses.get(house_id)
            if house is None:
                raise Refusal(401, "unknown_house")
            public_key = house.public_key
        text = "\n".join(
            (
                "HW1-request",
                "POST",
                request.path,
                house_id,
                headers.get("Home-Watch-Time", ""),
                once,
                hashlib.sha256(raw).hexdigest(),
            )
        )
        try:
            Ed25519PublicKey.from_public_bytes(to_bytes(public_key)).verify(
                to_bytes(headers.get("Home-Watch-Signature", "")), text.encode()
            )
        except (InvalidSignature, ValueError) as err:
            raise Refusal(401, "bad_signature") from err
        now = self.now()
        if abs(now - int(headers["Home-Watch-Time"])) > FIVE_MINUTES:
            raise Refusal(401, "clock")
        if house is None:
            return None
        if once in house.once:
            raise Refusal(401, "used_before")
        house.once = {o: t for o, t in house.once.items() if t > now - ONCE_LASTS}
        house.once[once] = now
        house.last_seen = now
        if house.ended and request.match_info["name"] != "end":
            payload = {
                "house": house.id,
                "line": once,
                "number": house.last_number + 1,
                "issued": now,
                "kind": "end",
            }
            raise Refusal(410, "ended", command=self.seal(payload))
        return house

    def _fine(self, house: HouseRecord, **more: Any) -> dict[str, Any]:
        """Return the three fields every good answer has."""
        send_now, house.ask_for_now = house.ask_for_now, False
        return {"accepted_to": house.accepted_to, "send_now": send_now, **more}

    async def _on_pair(
        self, _: None, body: dict[str, Any], request: web.Request
    ) -> dict[str, Any]:
        """Connect a house."""
        code = self._codes.get(_hash(str(body.get("code"))))
        public_key = body["public_key"]
        if (
            code is None
            or self.now() > code.until
            or code.public_key not in (None, public_key)
        ):
            raise Refusal(409, "code_refused")
        if code.answer is None:
            house_id = f"h_{to_text(secrets.token_bytes(12))}"
            code.public_key = public_key
            code.answer = {
                "house": house_id,
                "company": self.company,
                "home": code.home,
                "key": {
                    "id": self._key_id,
                    "public_key": to_text(self._key.public_key().public_bytes_raw()),
                },
            }
            self.houses[house_id] = HouseRecord(
                house_id, public_key, code.home, self.now(), self.now()
            )
        return code.answer

    async def _on_now(
        self, house: HouseRecord, body: dict[str, Any], request: web.Request
    ) -> dict[str, Any]:
        """Take over how the house is."""
        if self.turned_away:
            raise Refusal(403, self.turned_away)
        house.now = body
        house.devices = {device["id"]: device for device in body["devices"]}
        for device in body["devices"]:
            if device["kind"] == "water" and (device["value"] or {}).get("wet"):
                self._alert(house, device["id"])
        return self._fine(house)

    def _alert(self, house: HouseRecord, device: str) -> None:
        """Call somebody, once for each leak."""
        if not any(a["device"] == device and a["open"] for a in house.alerts):
            house.alerts.append({"device": device, "at": self.now(), "open": True})

    async def _on_events(
        self, house: HouseRecord, body: dict[str, Any], request: web.Request
    ) -> dict[str, Any]:
        """Take over what happened."""
        events = body["events"]
        if len(events) > self.largest_batch:
            raise Refusal(413, "too_large")
        if any(event["seq"] in self.bad_seqs for event in events):
            raise Refusal(400, "bad_message")
        if any(event["seq"] > house.accepted_to for event in events):
            house.lost += body["lost"]
        for event in events:
            if event["seq"] <= house.accepted_to:
                continue
            house.accepted_to = event["seq"]
            house.events.append(event)
            wet = event["kind"] == "reading" and (event["value"] or {}).get("wet")
            if wet and not event.get("late"):
                self._alert(house, event["device"])
        return self._fine(house)

    async def _on_alive(
        self, house: HouseRecord, body: dict[str, Any], request: web.Request
    ) -> dict[str, Any]:
        """Hear that the house is there."""
        return self._fine(house)

    async def _on_line(
        self, house: HouseRecord, body: dict[str, Any], request: web.Request
    ) -> dict[str, Any]:
        """Hold the line until there is a command."""
        if body["open"]:
            async with self._changed:
                house.line = body["line"]
                house.commands.clear()
                house.last_number = max(house.last_number, body["last_number"])
                self._changed.notify_all()
            house.line_until = self.now() + LINE_OPEN_AFTER
            return self._fine(house, commands=[])

        def ready() -> bool:
            return (
                self._runner is None
                or bool(house.commands)
                or house.line != body["line"]
            )

        house.waiting += 1
        self.busy -= 1
        try:
            with contextlib.suppress(TimeoutError):
                async with asyncio.timeout(WAIT_FOR_COMMAND), self._changed:
                    await self._changed.wait_for(ready)
        finally:
            self.busy += 1
            house.waiting = max(0, house.waiting - 1)
        if self._runner is None and request.transport:
            request.transport.abort()
        if house.line != body["line"]:
            return self._fine(house, commands=[], line_closed=True)
        house.line_until = self.now() + LINE_OPEN_AFTER
        commands, house.commands = house.commands, []
        return self._fine(house, commands=commands)

    async def _on_end(
        self, house: HouseRecord, body: dict[str, Any], request: web.Request
    ) -> dict[str, Any]:
        """Forget a house."""
        house.ended = body["reason"]
        house.devices = {}
        house.now = None
        return self._fine(house)


def _hash(code: str) -> str:
    """Return what is kept of a code."""
    return hashlib.sha256(code.replace("-", "").encode()).hexdigest()
