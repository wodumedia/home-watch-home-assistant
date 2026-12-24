"""The screens in Home Assistant."""

from homeassistant.data_entry_flow import FlowResultType
import pytest

from custom_components.home_watch import config_flow

from .conftest import NEVER, SEE, SWITCH, Stage


async def test_whole_way(stage: Stage) -> None:
    """A code, two lists, and the house is connected."""
    await stage.connect()
    assert stage.entry.title == "Lakeside cottage (Example Home Watch)"
    assert len(stage.record.devices) == sum(len(things) for things in SEE.values())
    assert stage.record.now["limits"] == {"low": 60, "high": 82, "unit": "°F"}


async def test_first_list(stage: Stage) -> None:
    """Nothing is ticked, and what the app may never see is not offered."""
    flow = await stage.start_flow()
    form = {"code": stage.app.make_code(), "address": stage.app.address}
    result = await stage.fill_in(flow["flow_id"], form)
    assert result["description_placeholders"] == {
        "company": "Example Home Watch",
        "home": "Lakeside cottage",
    }
    offered = {}
    for kind, part in result["data_schema"].schema.items():
        (tick, selector), *rest = part.schema.schema.items()
        assert not rest
        assert tick.default() == []
        offered[str(kind)] = {o["value"] for o in selector.config["options"]}
    assert offered == {
        kind: {stage.key(thing) for thing in things} for kind, things in SEE.items()
    }
    everything = set().union(*offered.values())
    assert not everything & {stage.key(thing) for thing in NEVER}


async def test_second_list(stage: Stage) -> None:
    """Only ticked lights, thermostats and valves, and nothing is ticked."""
    flow = await stage.start_flow()
    form = {"code": stage.app.make_code(), "address": stage.app.address}
    await stage.fill_in(flow["flow_id"], form)
    ticks = {"light": ["porch"], "garage": ["garage"], "thermostat": ["hallway"]}
    result = await stage.fill_in(flow["flow_id"], stage.see(ticks))
    fields = {str(field): field for field in result["data_schema"].schema}
    assert set(fields) == {"light", "thermostat", "low", "high"}
    assert fields["light"].default() == []
    assert fields["thermostat"].default() == []
    assert (fields["low"].default(), fields["high"].default()) == (60, 85)

    wrong = {"thermostat": [stage.key("hallway")], "low": 80, "high": 70}
    result = await stage.fill_in(flow["flow_id"], wrong)
    assert result["errors"] == {"base": "limits"}


async def test_only_seeing(stage: Stage) -> None:
    """Without anything to switch there is no second list."""
    await stage.connect(see={"water": ["kitchen_leak"]})
    assert stage.record.now["limits"] is None
    assert [d["may_switch"] for d in stage.record.now["devices"]] == [False]


@pytest.mark.parametrize(
    ("typed", "field", "error"),
    [
        ({"code": "ABCD"}, "code", "invalid_code"),
        ({"code": "ABCD-EFGH"}, "base", "code_refused"),
        ({"address": "http://example.com"}, "address", "invalid_address"),
        ({"address": "https://user:pass@example.com"}, "address", "invalid_address"),
        ({"address": "http://127.0.0.1:1"}, "base", "cannot_connect"),
    ],
)
async def test_mistakes(
    stage: Stage, typed: dict[str, str], field: str, error: str
) -> None:
    """A mistake is named, and can be corrected."""
    flow = await stage.start_flow()
    good = {"code": stage.app.make_code(), "address": stage.app.address}
    result = await stage.fill_in(flow["flow_id"], good | typed)
    assert result["errors"] == {field: error}
    result = await stage.fill_in(flow["flow_id"], good)
    assert result["step_id"] == "see"


async def test_nothing_ticked(stage: Stage) -> None:
    """An empty list is no connection."""
    flow = await stage.start_flow()
    form = {"code": stage.app.make_code(), "address": stage.app.address}
    await stage.fill_in(flow["flow_id"], form)
    result = await stage.fill_in(flow["flow_id"], stage.see({"light": []}))
    assert result["errors"] == {"base": "nothing_ticked"}


async def test_typed_like_a_person(stage: Stage) -> None:
    """Small letters, spaces, and an O for a zero."""
    code = stage.app.make_code().replace("0", "o").replace("1", "l").lower()
    flow = await stage.start_flow()
    form = {"code": f" {code} ".replace("-", " "), "address": stage.app.address}
    result = await stage.fill_in(flow["flow_id"], form)
    assert result["step_id"] == "see"


async def test_code_is_used_once(stage: Stage) -> None:
    """The second house with the same code is refused."""
    code = stage.app.make_code()
    form = {"code": code, "address": stage.app.address}
    first = await stage.start_flow()
    assert (await stage.fill_in(first["flow_id"], form))["step_id"] == "see"
    second = await stage.start_flow()
    result = await stage.fill_in(second["flow_id"], form)
    assert result["errors"] == {"base": "code_refused"}


async def test_code_is_old(stage: Stage) -> None:
    """After 10 minutes a code is worth nothing."""
    code = stage.app.make_code()
    stage.freezer.tick(601)
    flow = await stage.start_flow()
    form = {"code": code, "address": stage.app.address}
    result = await stage.fill_in(flow["flow_id"], form)
    assert result["errors"] == {"base": "code_refused"}


async def test_answer_got_lost(stage: Stage) -> None:
    """The app paired, the house never heard it, and the same code still works."""
    stage.app.lose_answers_to["pair"] = 1
    flow = await stage.start_flow()
    form = {"code": stage.app.make_code(), "address": stage.app.address}
    result = await stage.fill_in(flow["flow_id"], form)
    assert result["errors"] == {"base": "cannot_connect"}
    assert len(stage.app.houses) == 1
    result = await stage.fill_in(flow["flow_id"], form)
    assert result["step_id"] == "see"
    assert len(stage.app.houses) == 1


async def test_closed_halfway(stage: Stage) -> None:
    """Somebody closes the screens after the code: the app hears it."""
    flow = await stage.start_flow()
    form = {"code": stage.app.make_code(), "address": stage.app.address}
    await stage.fill_in(flow["flow_id"], form)
    stage.hass.config_entries.flow.async_abort(flow["flow_id"])
    (house,) = stage.app.houses.values()
    await stage.until(lambda: house.ended == "removed")


async def test_old_home_assistant(
    stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A version with the known hole gets no further than the first screen."""
    monkeypatch.setattr("custom_components.home_watch.HA_VERSION", "2026.12.1")
    result = await stage.start_flow()
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "old_home_assistant"


async def test_change_the_ticks(connected: Stage) -> None:
    """Changing shows the old ticks, and the app hears the new ones at once."""
    stage = connected
    options = stage.hass.config_entries.options
    result = await options.async_init(stage.entry.entry_id)
    light = result["data_schema"].schema["light"].schema.schema
    assert set(next(iter(light)).default()) == {
        stage.key(thing) for thing in SEE["light"]
    }
    result = await options.async_configure(
        result["flow_id"], stage.see({"light": ["porch"], "water": ["kitchen_leak"]})
    )
    fields = {str(field): field for field in result["data_schema"].schema}
    assert fields["light"].default() == [stage.key("porch")]
    result = await options.async_configure(result["flow_id"], {"light": []})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await stage.until(lambda: len(stage.record.devices) == 2)
    assert not any(d["may_switch"] for d in stage.record.devices.values())


async def test_ticked_and_gone(connected: Stage) -> None:
    """A device that is not there now keeps its tick in the list."""
    stage = connected
    stage.hass.states.async_remove(stage.entity("porch"))
    options = stage.hass.config_entries.options
    result = await options.async_init(stage.entry.entry_id)
    (selector,) = result["data_schema"].schema["light"].schema.schema.values()
    names = {o["value"]: o["label"] for o in selector.config["options"]}
    assert names[stage.key("porch")] == "Porch light (not there now)"
    result = await options.async_configure(result["flow_id"], stage.see(SEE))
    result = await options.async_configure(result["flow_id"], stage.switch(SWITCH))
    assert stage.key("porch") in stage.entry.options["switch"]


async def test_long_list_starts_folded(
    stage: Stage, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Short lists are open at once, a long one is folded until it has a tick."""
    monkeypatch.setattr(config_flow, "SHORT_LIST", 2)
    flow = await stage.start_flow()
    form = {"code": stage.app.make_code(), "address": stage.app.address}
    result = await stage.fill_in(flow["flow_id"], form)
    folded = {
        str(kind)
        for kind, part in result["data_schema"].schema.items()
        if part.options["collapsed"]
    }
    assert folded == {kind for kind, things in SEE.items() if len(things) > 2}
    assert folded
    see = {"light": ["porch"], "water": ["kitchen_leak"]}
    await stage.connect(see=see, switch={"light": ["porch"]})
    result = await stage.hass.config_entries.options.async_init(stage.entry.entry_id)
    lists = result["data_schema"].schema
    assert not lists["light"].options["collapsed"]
    assert not lists["water"].options["collapsed"]


def test_limits_make_sense() -> None:
    """What is filled in at first is within what can be set."""
    for lowest, highest, low, high in config_flow.LIMITS.values():
        assert lowest < low < high < highest
