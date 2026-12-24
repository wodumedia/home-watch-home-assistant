"""Signatures and checks of the messages between a house and the app.

PROTOCOL.md is the description of what happens here. This file knows nothing
about Home Assistant, so it can be tested and read on its own.
"""

import base64
import binascii
from dataclasses import dataclass
import hashlib
import json
import re
import secrets
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import (
    Ed25519PrivateKey,
    Ed25519PublicKey,
)

VERSION = "1"
PATH = "/houses/v1/"

HEADER_VERSION = "Home-Watch-Version"
HEADER_HOUSE = "Home-Watch-House"
HEADER_TIME = "Home-Watch-Time"
HEADER_ONCE = "Home-Watch-Once"
HEADER_SIGNATURE = "Home-Watch-Signature"

NO_HOUSE = "-"
CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
CODE_LENGTH = 8

COMMAND_MAX_AGE = 30_000
COMMAND_MAX_AHEAD = 5_000

# Every field a command must have, besides the five that all of them have.
COMMON_FIELDS = {"house", "line", "number", "issued", "kind"}
COMMAND_FIELDS: dict[str, tuple[set[str], ...]] = {
    "light": ({"device", "on"},),
    "thermostat": ({"device", "unit", "target"}, {"device", "unit", "low", "high"}),
    "close_water": ({"device"},),
    "end": (set(),),
}


class RefusedCommand(Exception):
    """A command that is not carried out."""

    def __init__(
        self, reason: str, number: int | None = None, device: str | None = None
    ) -> None:
        """Remember why, and for which command."""
        super().__init__(reason)
        self.reason = reason
        self.number = number
        self.device = device


@dataclass(frozen=True, slots=True)
class Command:
    """A command with the right signature."""

    house: str
    line: str
    number: int
    issued: int
    kind: str
    fields: dict[str, Any]

    @property
    def device(self) -> str | None:
        """Return the device the command is for."""
        device = self.fields.get("device")
        return device if isinstance(device, str) else None


def encode(data: bytes) -> str:
    """Write bytes as base64url without padding."""
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def decode(text: str) -> bytes:
    """Read base64url without padding. Raises ValueError when it is not that."""
    if not isinstance(text, str) or not re.fullmatch(r"[A-Za-z0-9_-]*", text):
        raise ValueError("not base64url")
    try:
        return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))
    except binascii.Error as err:
        raise ValueError("not base64url") from err


def new_once() -> str:
    """Return a number that is used once."""
    return encode(secrets.token_bytes(16))


def new_private_key() -> str:
    """Make the house's own key."""
    return encode(Ed25519PrivateKey.generate().private_bytes_raw())


def public_half(private_key: str) -> str:
    """Return the half of a key that may leave the house."""
    key = Ed25519PrivateKey.from_private_bytes(decode(private_key))
    return encode(key.public_key().public_bytes_raw())


def is_public_key(text: Any) -> bool:
    """Tell whether this can be a public key."""
    try:
        Ed25519PublicKey.from_public_bytes(decode(text))
    except TypeError, ValueError:
        return False
    return True


def clean_code(text: str) -> str | None:
    """Read a pairing code the way a person types it."""
    code = re.sub(r"[\s-]", "", text).upper()
    code = code.replace("O", "0").replace("I", "1").replace("L", "1")
    if len(code) != CODE_LENGTH or any(char not in CODE_ALPHABET for char in code):
        return None
    return code


def request_text(path: str, house: str, time: int, once: str, body: bytes) -> bytes:
    """Return the text a house signs."""
    lines = (
        "HW1-request",
        "POST",
        path,
        house,
        str(time),
        once,
        hashlib.sha256(body).hexdigest(),
    )
    return "\n".join(lines).encode()


def signed_headers(  # noqa: PLR0917
    private_key: str, path: str, house: str, time: int, once: str, body: bytes
) -> dict[str, str]:
    """Return the headers of a request."""
    key = Ed25519PrivateKey.from_private_bytes(decode(private_key))
    signature = key.sign(request_text(path, house, time, once, body))
    return {
        "Content-Type": "application/json",
        HEADER_VERSION: VERSION,
        HEADER_HOUSE: house,
        HEADER_TIME: str(time),
        HEADER_ONCE: once,
        HEADER_SIGNATURE: encode(signature),
    }


def open_command(envelope: Any, key_id: str, app_key: str, house: str) -> Command:
    """Check who sent a command and which house it is for."""
    try:
        if envelope["key"] != key_id:
            raise RefusedCommand("signature")
        payload = envelope["payload"]
        Ed25519PublicKey.from_public_bytes(decode(app_key)).verify(
            decode(envelope["signature"]), b"HW1-command\n" + payload.encode("ascii")
        )
        content = json.loads(decode(payload))
    except (
        InvalidSignature,
        AttributeError,
        KeyError,
        RecursionError,
        TypeError,
        ValueError,
    ) as err:
        raise RefusedCommand("signature") from err

    if not isinstance(content, dict):
        raise RefusedCommand("bad_command")
    number, issued = content.get("number"), content.get("issued")
    if type(number) is not int or type(issued) is not int:
        raise RefusedCommand("bad_command")
    device = content.get("device")
    known_device = device if isinstance(device, str) else None
    if content.get("house") != house:
        raise RefusedCommand("other_house", number, known_device)
    return Command(
        house=house,
        line=str(content.get("line")),
        number=number,
        issued=issued,
        kind=str(content.get("kind")),
        fields={k: v for k, v in content.items() if k not in COMMON_FIELDS},
    )


def check_age(command: Command, now: int) -> None:
    """Refuse a command that is too old, or that comes from the future."""
    if now - command.issued > COMMAND_MAX_AGE:
        raise RefusedCommand("old", command.number, command.device)
    if command.issued - now > COMMAND_MAX_AHEAD:
        raise RefusedCommand("clock", command.number, command.device)


def check_fields(command: Command) -> None:
    """Refuse a command this house does not understand completely."""
    allowed = COMMAND_FIELDS.get(command.kind)
    fields = command.fields
    good = allowed is not None and set(fields) in allowed
    if good and "device" in fields:
        good = isinstance(fields["device"], str)
    if good and "on" in fields:
        good = isinstance(fields["on"], bool)
    if good and "unit" in fields:
        good = fields["unit"] in ("°F", "°C")
    for name in ("target", "low", "high"):
        if good and name in fields:
            good = type(fields[name]) in (int, float) and abs(fields[name]) < 1000
    if not good:
        raise RefusedCommand("bad_command", command.number, command.device)
