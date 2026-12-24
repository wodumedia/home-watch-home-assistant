"""The finished examples, which the app is tested against too."""

import json
from pathlib import Path
from typing import Any

import pytest

from custom_components.home_watch import protocol

VECTORS = json.loads(
    (Path(__file__).parent.parent / "protocol-vectors.json").read_text(encoding="utf-8")
)
HOUSE = VECTORS["house"]
KEY = VECTORS["app_key"]


@pytest.mark.parametrize("example", VECTORS["requests"], ids=lambda e: e["path"])
def test_request(example: dict[str, Any]) -> None:
    """The add-on signs exactly like the examples."""
    headers = example["headers"]
    body = example["body"].encode()
    made = protocol.signed_headers(
        VECTORS["house_key"]["private"],
        example["path"],
        headers["Home-Watch-House"],
        int(headers["Home-Watch-Time"]),
        headers["Home-Watch-Once"],
        body,
    )
    assert made == headers
    text = protocol.request_text(
        example["path"],
        headers["Home-Watch-House"],
        int(headers["Home-Watch-Time"]),
        headers["Home-Watch-Once"],
        body,
    )
    assert text.decode() == example["signed_text"]


@pytest.mark.parametrize(
    "example", VECTORS["commands"], ids=lambda e: e["content"]["kind"]
)
def test_command(example: dict[str, Any]) -> None:
    """The add-on reads the commands of the examples."""
    command = protocol.open_command(
        example["envelope"], KEY["id"], KEY["public"], HOUSE
    )
    protocol.check_fields(command)
    content = dict(example["content"])
    for name in ("house", "line", "number", "issued", "kind"):
        assert getattr(command, name) == content.pop(name)
    assert command.fields == content


@pytest.mark.parametrize(
    "envelope",
    [
        None,
        [],
        "text",
        {},
        {"key": "k1"},
        {"key": "k1", "payload": 5, "signature": "AA"},
        {"key": "k1", "payload": "ä", "signature": "AA"},
        {"key": "k1", "payload": "AA", "signature": "A"},
        {"key": "k1", "payload": "AA", "signature": None},
        {**VECTORS["commands"][0]["envelope"], "key": "k2"},
        {
            **VECTORS["commands"][0]["envelope"],
            "payload": VECTORS["commands"][1]["envelope"]["payload"],
        },
    ],
)
def test_nonsense(envelope: Any) -> None:
    """Whatever arrives, it is refused and nothing breaks."""
    with pytest.raises(protocol.RefusedCommand) as caught:
        protocol.open_command(envelope, KEY["id"], KEY["public"], HOUSE)
    assert caught.value.reason == "signature"


@pytest.mark.parametrize(
    ("typed", "code"),
    [
        ("ABCD-EFGH", "ABCDEFGH"),
        (" abcd efgh ", "ABCDEFGH"),
        ("O1IL-0000", "01110000"),
        ("ABCD-EFG", None),
        ("ABCD-EFGU", None),
        ("", None),
    ],
)
def test_code(typed: str, code: str | None) -> None:
    """A code is read the way people type it."""
    assert protocol.clean_code(typed) == code
