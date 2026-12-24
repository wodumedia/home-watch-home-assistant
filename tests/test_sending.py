"""What the house tells the app, also when the way is blocked."""

from datetime import timedelta
import shutil
import sqlite3
from unittest.mock import patch

from homeassistant.helpers import (
    device_registry as dr,
    entity_registry as er,
    issue_registry as ir,
)
import pytest

from custom_components.home_watch.outbox import KEEP_FOR

from .conftest import NEVER, SEE, Stage

HOUR = 3600
DAY = 24 * HOUR


async def test_leak_at_once(connected: Stage) -> None:
    """Water is reported at once, and the kit closes the valve by itself."""
    await connected.do("leak", "kitchen_leak")
    await connected.until(lambda: connected.readings("kitchen_leak"))
    (event,) = connected.readings("kitchen_leak")
    assert event["value"] == {"wet": True}
    assert "late" not in event
    assert len(connected.record.alerts) == 1
    await connected.until(lambda: connected.readings("water"))
    assert connected.readings("water")[-1]["value"] == {"position": "closed"}


async def test_what_the_app_is_told(connected: Stage) -> None:
    """The full list has what the contract says, and nothing that leads to the house."""
    thing = connected.shown("kitchen_leak")
    assert thing.pop("since") > 1_600_000_000_000
    assert thing.pop("part_of") == connected.shown("kitchen_battery")["part_of"]
    assert thing == {
        "id": connected.id("kitchen_leak"),
        "kind": "water",
        "name": "Kitchen sink sensor Leak",
        "room": "Kitchen",
        "part_of_name": "Kitchen sink sensor",
        "maker": "Example Devices",
        "model": "Made-up",
        "may_switch": False,
        "answers": True,
        "value": {"wet": False},
    }
    values = {
        "water": {"position": "open"},
        "bedroom_humidity": {"percent": 52.0},
        "bedroom_temperature": {"degrees": 77.2, "unit": "°F"},
        "hallway": {
            "degrees": 77.0,
            "percent": 54.0,
            "target": 78.0,
            "low": None,
            "high": None,
            "mode": "cool",
            "doing": "idle",
            "unit": "°F",
        },
        "power": {"on": True},
        "internet": {"connected": True},
        "garage": {"position": "closed"},
        "garden": {"on": True},
        "driveway": {},
        "kitchen_battery": {"percent": 91.0},
        "heater_battery": {"low": False},
    }
    assert {t: connected.shown(t)["value"] for t in values} == values
    text = str(connected.app.requests)
    assert connected.entity("kitchen_leak") not in text
    assert connected.key("kitchen_leak") not in text


async def test_what_is_never_sent(connected: Stage) -> None:
    """Whatever is not ticked, or cannot be, stays in the house."""
    known = {connected.id(thing) for thing in NEVER}
    for thing in ("front_door", "movement", "smoke", "hue_lamp", "plug"):
        await connected.do("on", thing)
    await connected.do("set", "front_lock", locked=False)
    await connected.pass_time(65)
    assert not known & set(connected.record.devices)
    assert not connected.record.events


async def test_nest_is_marked(connected: Stage) -> None:
    """Nest readings carry the mark by which the app deletes them in 10 days."""
    marked = {
        d["name"] for d in connected.record.devices.values() if d.get("terms") == "nest"
    }
    assert marked == {"Hallway thermostat"}


async def test_device_goes_silent(connected: Stage) -> None:
    """A silent device is reported as such, without its old value."""
    await connected.do("silent", "kitchen_leak")
    await connected.until(lambda: connected.readings("kitchen_leak"))
    event = connected.readings("kitchen_leak")[-1]
    assert (event["answers"], event["value"]) == (False, None)
    await connected.do("leak", "kitchen_leak")
    await connected.do("back", "kitchen_leak")
    await connected.until(lambda: len(connected.readings("kitchen_leak")) == 2)
    assert connected.readings("kitchen_leak")[-1]["value"] == {"wet": True}


async def test_small_moves_wait(connected: Stage) -> None:
    """A tenth of a degree is not worth a message, half a degree is."""
    await connected.do("set", "bedroom_temperature", value=77.4)
    await connected.do("set", "bedroom_humidity", value=52.9)
    await connected.settle()
    assert not connected.record.events
    await connected.do("set", "bedroom_temperature", value=77.7)
    await connected.until(lambda: connected.readings("bedroom_temperature"))
    assert not connected.readings("bedroom_humidity")


async def test_sign_of_life(connected: Stage) -> None:
    """Every minute, and the whole list every 15 minutes."""
    connected.app.requests.clear()
    await connected.pass_time(30 * 60, 15)
    names = [name for name, _, _ in connected.app.requests]
    assert 28 <= names.count("alive") <= 31
    assert names.count("now") == 2


async def test_app_asks_for_everything(connected: Stage) -> None:
    """`send_now` brings the whole list."""
    connected.app.requests.clear()
    connected.record.ask_for_now = True
    await connected.pass_time(65)
    assert "now" in [name for name, _, _ in connected.app.requests]


@pytest.mark.parametrize(
    ("away", "step"),
    [(5 * 60, 5), (2 * HOUR, 120), (3 * DAY, 1800)],
    ids=["5 minutes", "2 hours", "3 days"],
)
async def test_internet_cut(connected: Stage, away: int, step: int) -> None:
    """Nothing is lost, everything comes in order, and nobody is called late."""
    stage = connected
    await stage.app.stop()
    await stage.do("leak", "kitchen_leak")
    await stage.pass_time(60)
    await stage.do("dry", "kitchen_leak")
    await stage.pass_time(away - 60, step)
    await stage.do("open", "garage")
    assert not stage.house.connected
    cut_at = len(stage.app.requests)

    await stage.app.start()
    await stage.pass_time(70)
    await stage.until(lambda: stage.house.connected)
    names = [n for n, status, _ in list(stage.app.requests)[cut_at:] if status == 200]
    names = [name for name in names if name != "line"]
    assert names[0] == "now"
    leak = stage.readings("kitchen_leak")
    assert [event["value"]["wet"] for event in leak] == [True, False]
    assert all(event["late"] for event in leak)
    assert leak[1]["at"] - leak[0]["at"] == pytest.approx(60_000, abs=1000)
    assert "late" not in stage.readings("garage")[-1]
    seqs = [event["seq"] for event in stage.record.events]
    assert seqs == sorted(set(seqs))
    assert stage.record.lost == 0
    assert not stage.record.alerts
    assert stage.house.outbox.waiting() == (0, None)
    assert stage.app.is_line_open(stage.record)


async def test_still_wet_after_the_cut(connected: Stage) -> None:
    """The late event calls nobody. The water that is there now does."""
    stage = connected
    await stage.app.stop()
    await stage.do("leak", "kitchen_leak")
    await stage.pass_time(2 * HOUR, 60)
    await stage.app.start()
    await stage.pass_time(70)
    assert stage.readings("kitchen_leak")[0]["late"]
    assert len(stage.record.alerts) == 1


async def test_cut_for_nine_days(connected: Stage) -> None:
    """After a week the oldest go, and the app hears how many."""
    stage = connected
    await stage.app.stop()
    for wet in ("leak", "dry", "leak", "dry"):
        await stage.do(wet, "kitchen_leak")
    await stage.pass_time(8 * DAY, 3 * HOUR)
    await stage.do("open", "garage")
    await stage.pass_time(DAY, 3 * HOUR)
    await stage.app.start()
    await stage.pass_time(70)
    assert not stage.readings("kitchen_leak")
    assert [e["value"]["position"] for e in stage.readings("garage")] == ["open"]
    # Four about the leak, and the valve that closed itself. Each is told once.
    assert stage.record.lost == 5
    await stage.do("close", "garage")
    await stage.until(lambda: len(stage.readings("garage")) == 2)
    assert stage.record.lost == 5


async def test_power_cut(connected: Stage) -> None:
    """What was written down survives, also when nothing was closed properly."""
    stage = connected
    await stage.app.stop()
    await stage.do("leak", "kitchen_leak")
    await stage.settle()
    path = stage.house.outbox._path
    copies = {p: p.read_bytes() for p in path.parent.glob(f"{path.stem}.*")}

    def put_back() -> None:
        for file, content in copies.items():
            file.write_bytes(content)

    await stage.restart(put_back)
    await stage.app.start()
    await stage.pass_time(200)
    assert stage.readings("kitchen_leak")[0]["value"] == {"wet": True}


async def test_answer_got_lost(connected: Stage) -> None:
    """The app has the events and the house does not know. They count once."""
    stage = connected
    stage.app.lose_answers_to["events"] = 1
    await stage.do("open", "garage")
    await stage.settle()
    assert stage.house.outbox.waiting()[0] == 1
    await stage.pass_time(15)
    assert len(stage.readings("garage")) == 1
    assert stage.house.outbox.waiting()[0] == 0


async def test_same_message_twice(connected: Stage) -> None:
    """The same events once more: the app answers, and counts nothing double."""
    stage = connected
    await stage.do("leak", "kitchen_leak")
    await stage.settle()
    before = len(stage.record.events)
    body = next(b for name, _, b in stage.app.requests if name == "events")
    answer = await stage.house.link.call("events", body)
    assert answer["accepted_to"] == stage.record.accepted_to
    assert len(stage.record.events) == before
    assert len(stage.record.alerts) == 1


async def test_app_is_down(connected: Stage) -> None:
    """An app with errors for an hour: everything waits and nothing is deleted."""
    stage = connected
    stage.app.always = (503, "down")
    await stage.do("open", "garage")
    await stage.pass_time(HOUR, 30)
    assert not stage.record.events
    asked = len(stage.app.requests)
    assert asked < 200
    stage.app.always = None
    await stage.pass_time(70)
    assert stage.readings("garage")
    assert stage.house.connected


@pytest.mark.parametrize(
    ("answer", "issue"),
    [
        ((401, "unknown_house"), "not_known"),
        ((401, "bad_signature"), "not_known"),
        ((410, "ended"), "not_known"),
        ((403, "old_addon"), "too_old"),
        ((403, "old_home_assistant"), "too_old"),
    ],
)
async def test_not_accepted(
    connected: Stage, answer: tuple[int, str], issue: str
) -> None:
    """The house keeps its key, says so in Home Assistant, and asks every hour."""
    stage = connected
    issues = ir.async_get(stage.hass)
    stage.app.always = answer
    await stage.do("open", "garage")
    await stage.pass_time(130)
    assert issues.async_get_issue("home_watch", issue)
    asked = stage.app.served
    await stage.pass_time(50 * 60, 60)
    assert stage.app.served == asked
    assert stage.entry.state.name == "LOADED"
    stage.app.always = None
    await stage.pass_time(20 * 60, 60)
    assert stage.readings("garage")
    assert stage.app.is_line_open(stage.record)
    assert not issues.async_get_issue("home_watch", issue)


async def test_slow_down(connected: Stage) -> None:
    """The house waits as long as the app says."""
    stage = connected
    stage.app.always = (429, "slow_down")
    await stage.do("open", "garage")
    await stage.pass_time(30)
    asked = stage.app.served
    await stage.pass_time(80)
    assert stage.app.served - asked <= 1
    stage.app.always = None
    await stage.pass_time(60)
    assert stage.readings("garage")


async def test_clock_of_the_house_is_wrong(connected: Stage) -> None:
    """Six hours off: the house takes over the time of the app."""
    stage = connected
    stage.app.clock_wrong_by = 6 * HOUR * 1000
    await stage.do("open", "garage")
    await stage.pass_time(60)
    (event,) = stage.readings("garage")
    assert abs(event["at"] - stage.app.now()) < 7 * HOUR * 1000
    await stage.do("close", "garage")
    await stage.settle()
    assert abs(stage.readings("garage")[-1]["at"] - stage.app.now()) < 5000
    assert stage.app.is_line_open(stage.record)


async def test_one_bad_event(connected: Stage) -> None:
    """An event the app cannot read does not hold up the others."""
    stage = connected
    await stage.app.stop()
    await stage.do("open", "garage")
    await stage.do("open", "gate")
    await stage.do("on", "porch")
    await stage.settle()
    first = stage.house.outbox.first(3)
    stage.app.bad_seqs = {first[1]["seq"]}
    await stage.app.start()
    await stage.pass_time(70)
    assert [e["seq"] for e in stage.record.events] == [first[0]["seq"], first[2]["seq"]]
    await stage.do("off", "porch")
    await stage.settle()
    assert stage.record.lost == 1


async def test_too_many_at_once(connected: Stage) -> None:
    """The app wants smaller pieces."""
    stage = connected
    await stage.app.stop()
    for number in range(30):
        await stage.do("open" if number % 2 else "close", "garage")
        await stage.do("on" if number % 2 else "off", "porch")
        await stage.pass_time(61, 61)
    waiting, _ = stage.house.outbox.waiting()
    assert waiting > 40
    stage.app.largest_batch = 7
    await stage.app.start()
    await stage.pass_time(70)
    assert stage.house.outbox.waiting() == (0, None)
    assert len(stage.record.events) == waiting


async def test_flapping(connected: Stage) -> None:
    """A loose contact does not flood the app, and its last word arrives."""
    stage = connected
    for number in range(101):
        await stage.do("dry" if number % 2 else "leak", "laundry_leak")
    await stage.settle()
    assert len(stage.readings("laundry_leak")) == 20
    await stage.pass_time(70)
    assert stage.readings("laundry_leak")[-1]["value"] == {"wet": True}
    assert len(stage.readings("laundry_leak")) == 21


async def test_flood_does_not_stop_the_others(connected: Stage) -> None:
    """The limit is per device: a real leak elsewhere is reported at once."""
    stage = connected
    for number in range(101):
        await stage.do("dry" if number % 2 else "leak", "laundry_leak")
    await stage.do("leak", "kitchen_leak")
    await stage.settle()
    assert stage.readings("kitchen_leak")


async def test_app_put_back(connected: Stage) -> None:
    """The app was restored from an older backup: the house just goes on."""
    stage = connected
    await stage.do("open", "garage")
    await stage.settle()
    backup = stage.app.copy()
    await stage.do("close", "garage")
    await stage.do("leak", "kitchen_leak")
    await stage.settle()
    stage.app.put_back(backup)
    await stage.pass_time(70)
    assert stage.shown("garage")["value"] == {"position": "closed"}
    assert stage.shown("kitchen_leak")["value"] == {"wet": True}
    await stage.do("open", "gate")
    await stage.settle()
    assert stage.readings("gate")


async def test_house_put_back(connected: Stage) -> None:
    """Home Assistant was restored: old numbers are not used twice."""
    stage = connected
    path = stage.house.outbox._path
    old = path.with_name("old_backup")
    await stage.hass.config_entries.async_unload(stage.entry.entry_id)
    shutil.copy(path, old)
    await stage.hass.config_entries.async_setup(stage.entry.entry_id)
    for _ in range(3):
        await stage.do("open", "garage")
        await stage.do("close", "garage")
    await stage.settle()
    before = len(stage.record.events)
    await stage.restart(lambda: shutil.copy(old, path))
    await stage.do("open", "gate")
    await stage.settle()
    assert stage.readings("gate")
    assert len(stage.record.events) == before + 1


async def test_damaged_file(connected: Stage) -> None:
    """A file that cannot be read is put aside, and the house goes on."""
    stage = connected
    path = stage.house.outbox._path
    await stage.restart(lambda: path.write_bytes(b"not a database" * 1000))
    await stage.do("open", "garage")
    await stage.settle()
    assert stage.readings("garage")


async def test_disk_is_full(connected: Stage) -> None:
    """Without room on the disk the app still hears about water."""
    stage = connected
    full = sqlite3.OperationalError("database or disk is full")
    with patch.object(stage.house.outbox, "add", side_effect=full):
        await stage.do("leak", "kitchen_leak")
        await stage.until(lambda: stage.shown("kitchen_leak")["value"]["wet"])
        assert len(stage.record.alerts) == 1
    await stage.pass_time(65)
    assert stage.readings("kitchen_leak")


async def test_renamed_in_home_assistant(connected: Stage) -> None:
    """A new name and a new room arrive, and it stays the same device."""
    stage = connected
    registry = er.async_get(stage.hass)
    entry = registry.async_update_entity(
        stage.entity("porch"), new_entity_id="light.front"
    )
    dr.async_get(stage.hass).async_update_device(
        entry.device_id, name_by_user="Front light"
    )
    await stage.settle()
    await stage.do("on", "porch")
    await stage.settle()
    assert stage.readings("porch")[-1]["value"] == {"on": True}
    stage.record.ask_for_now = True
    await stage.pass_time(65)
    assert stage.shown("porch")["name"] == "Front light"


async def test_nothing_before_the_start(stage: Stage) -> None:
    """The number of ticks is the number of devices, not one more."""
    await stage.connect(see={"garage": SEE["garage"]})
    await stage.do("leak", "kitchen_leak")
    await stage.pass_time(65)
    assert len(stage.record.devices) == 1
    assert not stage.record.events


def test_a_week() -> None:
    """What the contract says about keeping."""
    assert timedelta(milliseconds=KEEP_FOR) == timedelta(days=7)
