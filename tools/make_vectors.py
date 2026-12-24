"""Write protocol-vectors.json: finished examples of every signature."""

import importlib.util
import json
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).parent.parent
spec = importlib.util.spec_from_file_location(
    "protocol", ROOT / "custom_components/home_watch/protocol.py"
)
protocol = importlib.util.module_from_spec(spec)
__import__("sys").modules["protocol"] = protocol
spec.loader.exec_module(protocol)

# Keys that everybody can read. They are for these examples and nothing else.
HOUSE_KEY = protocol.encode(bytes(range(32)))
APP_KEY = protocol.encode(bytes(range(32, 64)))
HOUSE = "h_example_0001"
LINE = protocol.encode(bytes(range(64, 80)))
TIME = 1798124645123


def request(name: str, house: str, number: int, body: dict) -> dict:
    """Make one signed request."""
    raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode()
    once = protocol.encode(bytes([number] * 16))
    path = protocol.PATH + name
    return {
        "path": path,
        "body": raw.decode(),
        "headers": protocol.signed_headers(HOUSE_KEY, path, house, TIME, once, raw),
        "signed_text": protocol.request_text(path, house, TIME, once, raw).decode(),
    }


def command(content: dict) -> dict:
    """Make one signed command."""
    payload = protocol.encode(
        json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode()
    )
    key = Ed25519PrivateKey.from_private_bytes(protocol.decode(APP_KEY))
    signature = protocol.encode(key.sign(b"HW1-command\n" + payload.encode()))
    return {
        "content": content,
        "envelope": {"key": "k1", "payload": payload, "signature": signature},
    }


def common(number: int, kind: str) -> dict:
    """Return the fields every command has."""
    return {
        "house": HOUSE,
        "line": LINE,
        "number": number,
        "issued": TIME,
        "kind": kind,
    }


reading = {"seq": 1043, "kind": "reading", "at": TIME, "device": "d1", "answers": True}
vectors = {
    "about": "Examples for PROTOCOL.md. The keys are public: never use them.",
    "house_key": {"private": HOUSE_KEY, "public": protocol.public_half(HOUSE_KEY)},
    "app_key": {
        "id": "k1",
        "private": APP_KEY,
        "public": protocol.public_half(APP_KEY),
    },
    "house": HOUSE,
    "requests": [
        request(
            "pair",
            "-",
            1,
            {
                "code": "ABCDEFGH",
                "public_key": protocol.public_half(HOUSE_KEY),
                "addon": "1.0.0",
                "home_assistant": "2026.12.3",
            },
        ),
        request(
            "alive",
            HOUSE,
            2,
            {"waiting": 0, "oldest": None, "running_since": TIME - 60_000},
        ),
        request(
            "events",
            HOUSE,
            3,
            {
                "events": [
                    {
                        **reading,
                        "value": {"degrees": 76.5, "unit": "°F"},
                    }
                ],
                "lost": 0,
            },
        ),
    ],
    "commands": [
        command({**common(17, "light"), "device": "d2", "on": False}),
        command(
            {**common(18, "thermostat"), "device": "d3", "unit": "°F", "target": 78}
        ),
        command({**common(19, "close_water"), "device": "d4"}),
        command(common(20, "end")),
    ],
}

(ROOT / "protocol-vectors.json").write_text(
    json.dumps(vectors, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
)
