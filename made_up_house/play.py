"""Starts the made-up house and plays with it. Use `./made-up-house help`."""

import argparse
import asyncio
import contextlib
from datetime import datetime
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
from typing import Any

import aiohttp
from aiohttp import web

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from made_up_house.stand_in_app import StandInApp  # noqa: E402
from made_up_house.ticks import SEE, SWITCH  # noqa: E402

HOME = ROOT / ".made-up-house"
CONFIG = HOME / "config"
RUNNING = HOME / "running.json"
KEPT = HOME / "kept.json"
LOG = HOME / "home-assistant.log"
PORT = 8124
# Known to everybody. Home Assistant listens on this computer only.
USER = {"name": "Test", "username": "test", "password": "made-up-house"}

NETWORK = {
    "server_host": ["127.0.0.1"],
    "cors_allowed_origins": [],
    "login_attempts_threshold": -1,
    "ip_ban_enabled": True,
    "ssl_profile": "intermediate_v6",
    "ssl_peer_certificate_remote": False,
    "use_x_frame_options": True,
    "created_at": "2026-01-01T00:00:00+00:00",
    "error": None,
    "error_message": None,
}

CONFIGURATION = """\
# Written by made_up_house/play.py. There is no default_config here on purpose:
# it would look for real devices on the network.
homeassistant:
  name: Made-up house
  unit_system: us_customary
  time_zone: America/New_York
  country: US
frontend:
config:
logbook:
made_up_house:
logger:
  default: warning
  logs:
    custom_components.home_watch: info
"""

HELP = """\
./made-up-house start                 a new house, connected to a stand-in for the app
./made-up-house start --by-hand       the same, but you go through the screens yourself
./made-up-house start --app URL --code CODE
                                      connect it to a real copy of the app
                                      (the house is kept for the next start; --new for a new one)

While it runs, from another terminal:
  look                                how everything is, what it reports, what the app knows
  leak THING     dry THING            kitchen_leak, heater_leak, laundry_leak
  open THING     close THING          garage, gate, shade, water
  on THING       off THING            power, internet, porch, living, garden, ...
  set THING name=value ...            set bedroom_humidity value=71
  silent THING                        it is no longer online
  stuck THING                         it does nothing when asked, and says nothing
  slow THING     refuse THING         it needs 10 seconds; it gives an error
  lie THING name=value ...            it reports what is not so: lie water position=closed
  guess THING                         it does nothing, and Home Assistant assumes that it did
  back THING                          well again
  by_hand water  by_itself water      whether the leak kit closes the valve by itself
  internet off | hang | on            cut the way to the app; hang: nothing answers
  restart                             restart Home Assistant
  power-cut [SECONDS]                 kill Home Assistant, and start it again after a while
  code                                a new code of the stand-in, to connect by hand
  press light porch on [age=31]       a button in the stand-in. age: how many seconds old
  press thermostat hallway 74         or two: press thermostat upstairs 68 78
  press close_water water
  again                               hand over the last command once more
  end                                 the office ends the connection
  stop
"""


def say(text: str) -> None:
    """Print a line with the time."""
    print(f"{datetime.now():%H:%M:%S}  {text}", flush=True)  # noqa: T201


class Wire:
    """The internet of the house: everything to the app goes through here."""

    def __init__(self, target: str) -> None:
        """Remember where the app is."""
        self.target = target.rstrip("/")
        self.state = "on"
        self._changed = asyncio.Event()
        self._session: aiohttp.ClientSession | None = None
        self._runner: web.AppRunner | None = None
        self.address = ""

    async def start(self, port: int) -> None:
        """Listen."""
        self._session = aiohttp.ClientSession(auto_decompress=False)
        app = web.Application()
        app.router.add_route("*", "/{path:.*}", self._pass_on)
        self._runner = web.AppRunner(app, access_log=None, shutdown_timeout=0.1)
        await self._runner.setup()
        site = web.TCPSite(self._runner, "127.0.0.1", port)
        await site.start()
        self.address = f"http://127.0.0.1:{self._runner.addresses[0][1]}"

    async def stop(self) -> None:
        """Take the wire away."""
        self.switch("off")
        if self._runner:
            await self._runner.cleanup()
        if self._session:
            await self._session.close()

    def switch(self, state: str) -> None:
        """Cut the wire, or mend it. Whatever is under way is lost."""
        self.state = state
        self._changed.set()
        self._changed = asyncio.Event()

    async def _pass_on(self, request: web.Request) -> web.StreamResponse:
        """Carry one request over, unless the wire is cut meanwhile."""
        changed = self._changed
        if self.state == "on":
            carry = asyncio.create_task(self._carry(request))
            cut = asyncio.create_task(changed.wait())
            done, _ = await asyncio.wait(
                {carry, cut}, return_when=asyncio.FIRST_COMPLETED
            )
            cut.cancel()
            if carry in done:
                return carry.result()
            carry.cancel()
        if self.state == "hang":
            await self._changed.wait()
        if request.transport:
            request.transport.abort()
        return web.Response(status=502)

    async def _carry(self, request: web.Request) -> web.Response:
        """Ask the app and bring its answer back."""
        body = await request.read()
        leave_out = {"host", "content-length", "transfer-encoding", "connection"}
        headers = {
            k: v for k, v in request.headers.items() if k.lower() not in leave_out
        }
        try:
            async with self._session.request(
                request.method,
                f"{self.target}{request.rel_url}",
                data=body,
                headers=headers,
                allow_redirects=False,
            ) as answer:
                headers = {
                    k: v
                    for k, v in answer.headers.items()
                    if k.lower() not in leave_out
                }
                return web.Response(
                    status=answer.status, headers=headers, body=await answer.read()
                )
        except aiohttp.ClientError:
            return web.Response(status=502)


class HomeAssistant:
    """The program itself, and what we ask of it."""

    def __init__(self, port: int) -> None:
        """Remember where it will listen."""
        self.address = f"http://127.0.0.1:{port}"
        self.port = port
        self.process: subprocess.Popen[bytes] | None = None
        self.stopping = False
        self._session: aiohttp.ClientSession | None = None
        self._token = ""

    def prepare(self) -> None:
        """Write the settings and copy both integrations."""
        CONFIG.mkdir(parents=True, exist_ok=True)
        (CONFIG / "configuration.yaml").write_text(CONFIGURATION, encoding="utf-8")
        target = CONFIG / "custom_components"
        shutil.rmtree(target, ignore_errors=True)
        for source in (
            ROOT / "custom_components" / "home_watch",
            ROOT / "made_up_house" / "custom_components" / "made_up_house",
        ):
            shutil.copytree(
                source,
                target / source.name,
                ignore=shutil.ignore_patterns("__pycache__"),
            )
        kept = CONFIG / ".storage"
        kept.mkdir(exist_ok=True)
        # Written here and not in the settings: there it would be on trial for five
        # minutes, and then Home Assistant would listen to the whole network.
        network = {"stable": NETWORK | {"server_port": self.port}, "pending": None}
        content = {
            "version": 3,
            "minor_version": 2,
            "key": "http",
            "data": network | {"yaml_migration_done": True},
        }
        (kept / "http").write_text(json.dumps(content), encoding="utf-8")
        if not (kept / "onboarding").exists():
            done = ["core_config", "analytics", "integration"]
            content = {"version": 4, "key": "onboarding", "data": {"done": done}}
            (kept / "onboarding").write_text(json.dumps(content), encoding="utf-8")

    async def start(self) -> None:
        """Start it and sign in."""
        # Home Assistant fetches the parts it needs with the tools beside this Python.
        path = f"{Path(sys.executable).parent}{os.pathsep}{os.environ['PATH']}"
        with LOG.open("ab") as log:
            self.process = subprocess.Popen(  # noqa: ASYNC220
                [sys.executable, "-m", "homeassistant", "--config", str(CONFIG)],
                # Elsewhere it would find the add-on of this repository, not the copy.
                cwd=CONFIG,
                stdout=log,
                stderr=log,
                env={**os.environ, "PATH": path},
            )
        self._session = self._session or aiohttp.ClientSession()
        await self._sign_in()
        for _ in range(1200):
            self._must_run()
            with contextlib.suppress(aiohttp.ClientError, ValueError):
                state = (await self.ask("GET", "/api/config"))["state"]
                # The invented devices come a little later than the rest.
                if state == "RUNNING" and set(await self.keys()) >= set(
                    await self.look()
                ):
                    return
            await asyncio.sleep(0.5)
        raise SystemExit(f"The invented devices did not come. See {LOG}")

    def _must_run(self) -> None:
        """Give up when the program has stopped by itself."""
        if self.process.poll() is not None:
            raise SystemExit(f"Home Assistant stopped. See {LOG}")

    async def _sign_in(self) -> None:
        """Make the user when there is none, and get a pass."""
        client = f"{self.address}/"
        for _ in range(600):
            self._must_run()
            with contextlib.suppress(aiohttp.ClientError, KeyError, ValueError):
                async with self._session.get(
                    f"{self.address}/api/onboarding"
                ) as answer:
                    steps = await answer.json() if answer.status == 200 else []
                if any(s["step"] == "user" and not s["done"] for s in steps):
                    async with self._session.post(
                        f"{self.address}/api/onboarding/users",
                        json={**USER, "client_id": client, "language": "en"},
                    ) as answer:
                        code = (await answer.json())["auth_code"]
                else:
                    code = await self._log_in(client)
                async with self._session.post(
                    f"{self.address}/auth/token",
                    data={
                        "grant_type": "authorization_code",
                        "code": code,
                        "client_id": client,
                    },
                ) as answer:
                    self._token = (await answer.json())["access_token"]
                return
            await asyncio.sleep(0.5)
        raise SystemExit(f"Home Assistant did not start. See {LOG}")

    async def _log_in(self, client: str) -> str:
        """Sign in like a person."""
        async with self._session.post(
            f"{self.address}/auth/login_flow",
            json={
                "client_id": client,
                "handler": ["homeassistant", None],
                "redirect_uri": client,
            },
        ) as answer:
            flow = (await answer.json())["flow_id"]
        async with self._session.post(
            f"{self.address}/auth/login_flow/{flow}",
            json={
                "client_id": client,
                "username": USER["username"],
                "password": USER["password"],
            },
        ) as answer:
            return (await answer.json())["result"]

    async def ask(self, method: str, path: str, body: Any = None) -> Any:
        """Ask Home Assistant something."""
        for again in (True, False):
            async with self._session.request(
                method,
                f"{self.address}{path}",
                json=body,
                headers={"Authorization": f"Bearer {self._token}"},
            ) as answer:
                if answer.status == 401 and again:
                    await self._sign_in()
                    continue
                text = await answer.text()
                if answer.status >= 400:
                    raise ValueError(f"Home Assistant says {answer.status}: {text}")
                return json.loads(text) if text else None
        return None

    async def do(self, what: str, thing: str, change: dict[str, Any]) -> None:
        """Let something happen in the house."""
        await self.ask(
            "POST",
            "/api/services/made_up_house/do",
            {"what": what, "thing": thing, "change": change},
        )

    async def look(self) -> dict[str, Any]:
        """Return how everything is."""
        answer = await self.ask(
            "POST", "/api/services/made_up_house/look?return_response", {}
        )
        return answer["service_response"]

    async def keys(self) -> dict[str, str]:
        """Return what the tick boxes stand for, by thing."""
        async with self._session.ws_connect(f"{self.address}/api/websocket") as ws:
            await ws.receive_json()
            await ws.send_json({"type": "auth", "access_token": self._token})
            await ws.receive_json()
            await ws.send_json({"id": 1, "type": "config/entity_registry/list"})
            entries = (await ws.receive_json())["result"]
        return {
            entry["unique_id"]: entry["id"]
            for entry in entries
            if entry["platform"] == "made_up_house"
        }

    async def connect(self, address: str, code: str) -> str:
        """Go through the screens of the add-on. Return the house's id."""
        flows = "/api/config/config_entries/flow"
        flow = await self.ask("POST", flows, {"handler": "home_watch"})
        here = f"{flows}/{flow['flow_id']}"
        answer = await self.ask("POST", here, {"code": code, "address": address})
        if answer.get("errors"):
            raise SystemExit(f"The add-on says: {answer['errors']}")
        keys = await self.keys()
        see = {k: {"devices": [keys[t] for t in things]} for k, things in SEE.items()}
        answer = await self.ask("POST", here, see)
        switch = {
            name: [keys[thing] for thing in value] if isinstance(value, list) else value
            for name, value in SWITCH.items()
        }
        answer = await self.ask("POST", here, switch)
        if answer["type"] != "create_entry":
            raise SystemExit(f"The add-on says: {answer}")
        for _ in range(60):
            # Home Assistant writes its file a little later.
            if house := self.house():
                return house
            await asyncio.sleep(0.5)
        raise SystemExit(f"The add-on did not stay connected. See {LOG}")

    @staticmethod
    def house() -> str | None:
        """Return the id of the connected house, from Home Assistant's own file."""
        file = CONFIG / ".storage" / "core.config_entries"
        if not file.exists():
            return None
        entries = json.loads(file.read_text(encoding="utf-8"))["data"]["entries"]
        found = [e["data"]["house"] for e in entries if e["domain"] == "home_watch"]
        return found[0] if found else None

    async def halt(self, *, hard: bool = False) -> None:
        """Stop it, properly or as when the power goes."""
        if self.process and self.process.poll() is None:
            self.process.send_signal(signal.SIGKILL if hard else signal.SIGTERM)
            await asyncio.get_running_loop().run_in_executor(None, self.process.wait)

    async def close(self) -> None:
        """Stop for good."""
        await self.halt()
        if self._session:
            await self._session.close()


class Play:
    """Everything that runs, and the orders from the other terminal."""

    def __init__(self, args: argparse.Namespace) -> None:
        """Remember how it was started."""
        self.args = args
        self.app = None if args.app else StandInApp()
        self.wire: Wire | None = None
        self.ha = HomeAssistant(args.port)
        self.house: str | None = None
        self.last: dict[str, str] | None = None
        self.stopped = asyncio.Event()

    async def run(self) -> None:
        """Start everything, wait for `stop`, and clean up."""
        loop = asyncio.get_running_loop()
        for name in (signal.SIGINT, signal.SIGTERM):
            loop.add_signal_handler(name, self.stopped.set)
        kept = json.loads(KEPT.read_text(encoding="utf-8")) if KEPT.exists() else {}
        keep = (
            self.app is None and not self.args.new and kept.get("app") == self.args.app
        )
        if not keep and CONFIG.exists():
            shutil.rmtree(CONFIG)
            kept = {}
        HOME.mkdir(exist_ok=True)
        with socket.socket() as probe:
            if not probe.connect_ex(("127.0.0.1", self.args.port)):
                raise SystemExit(
                    f"Something listens on port {self.args.port} already. Another "
                    "one: --port 8125"
                )
        LOG.unlink(missing_ok=True)
        if self.app:
            await self.app.start()
        self.wire = Wire(self.args.app or self.app.address)
        # The add-on remembers this address, so a kept house needs the same one.
        await self.wire.start(kept.get("wire", 0))
        runner = web.AppRunner(self._orders(), access_log=None, shutdown_timeout=0.1)
        await runner.setup()
        site = web.TCPSite(runner, "127.0.0.1", 0)
        await site.start()
        try:
            starting = asyncio.create_task(self._start_house())
            stopping = asyncio.create_task(self.stopped.wait())
            await asyncio.wait(
                {starting, stopping}, return_when=asyncio.FIRST_COMPLETED
            )
            if not starting.done():
                starting.cancel()
                return
            starting.result()
            KEPT.write_text(
                json.dumps(
                    {
                        "app": self.args.app,
                        "wire": int(self.wire.address.rpartition(":")[2]),
                    }
                ),
                encoding="utf-8",
            )
            RUNNING.write_text(
                json.dumps({"orders": runner.addresses[0][1], "pid": os.getpid()}),
                encoding="utf-8",
            )
            await self.stopped.wait()
        finally:
            say("Stopping")
            RUNNING.unlink(missing_ok=True)
            await runner.cleanup()
            await self.ha.close()
            await self.wire.stop()
            if self.app:
                await self.app.stop()

    async def _start_house(self) -> None:
        """Start Home Assistant and connect the add-on."""
        say("Starting Home Assistant. The first time it fetches parts: some minutes.")
        self.ha.prepare()
        await self.ha.start()
        say(f"Home Assistant: {self.ha.address}  user test, password made-up-house")
        self.house = self.ha.house()
        code = self.args.code or (self.app.make_code() if self.app else None)
        if self.house:
            say("The house was connected before")
        elif code and not self.args.by_hand:
            self.house = await self.ha.connect(self.wire.address, code)
            say(f"Connected as {self.house}")
        if not self.house:
            say(f"Connect it yourself. Address {self.wire.address}  code {code}")
        say("Ready. ./made-up-house help shows what you can do")

    def _orders(self) -> web.Application:
        """Return the small server that listens to the other terminal."""

        async def take(request: web.Request) -> web.Response:
            words = await request.json()
            try:
                return web.json_response({"text": await self.order(words)})
            except aiohttp.ClientError:
                text = f"Home Assistant does not answer. See {LOG}"
                return web.json_response({"text": text, "wrong": True})
            except (IndexError, KeyError, TypeError, ValueError) as err:
                text = f"That did not work: {err or type(err).__name__}"
                return web.json_response({"text": text, "wrong": True})

        app = web.Application()
        app.router.add_post("/", take)
        return app

    async def order(self, words: list[str]) -> str:
        """Carry out one order."""
        say(" ".join(words))
        what, *rest = words
        match what:
            case "stop":
                self.stopped.set()
                return "Stopping"
            case "internet":
                if rest[0] not in ("on", "off", "hang"):
                    raise ValueError("internet on, off or hang")
                self.wire.switch(rest[0])
                return f"The internet is {rest[0]}"
            case "restart":
                await self.ha.halt()
                await self.ha.start()
                return "Home Assistant is back"
            case "power-cut":
                await self.ha.halt(hard=True)
                await asyncio.sleep(float(rest[0]) if rest else 0)
                await self.ha.start()
                return "The power is back"
            case "look":
                return await self._look()
            case "code" | "press" | "again" | "end":
                return await self._office(what, rest)
        thing, *pairs = rest
        await self.ha.do(what, thing, _fields(pairs))
        return "Done"

    def _record(self) -> Any:
        """Return what the stand-in keeps of this house, also when connected by hand."""
        self.house = self.ha.house() or self.house
        return self.app.houses.get(self.house or "") if self.app else None

    async def _office(self, what: str, rest: list[str]) -> str:
        """Do what the office does. Only the stand-in lets us."""
        if self.app is None:
            raise ValueError(
                "this house is connected to a real app: use its own buttons"
            )
        if what == "code":
            return f"Address {self.wire.address}  code {self.app.make_code()}"
        if (record := self._record()) is None:
            raise ValueError("this house is not connected yet")
        if what == "end":
            if await self.app.press(record, "end") is None:
                self.app.end(record)
            return "Ended"
        if what == "again":
            if self.last is None:
                raise ValueError("there was no command yet")
            await self.app.hand_over(record, self.last)
            return "Handed over once more"
        if not self.app.is_line_open(record):
            return "The house is not connected. No command was made"
        fields = _command([w for w in rest if "=" not in w])
        extra = _fields([w for w in rest if "=" in w])
        from custom_components.home_watch.catalog import device_id  # noqa: PLC0415

        key = (await self.ha.keys())[fields.pop("thing")]
        record.last_number += 1
        self.last = self.app.seal(
            {
                "house": record.id,
                "line": record.line,
                "number": record.last_number,
                "issued": self.app.now() - int(extra.get("age", 0) * 1000),
                "kind": rest[0],
                "device": device_id(record.id, key),
                **fields,
            }
        )
        await self.app.hand_over(record, self.last)
        for _ in range(650):
            result = self.app.result_of(record, record.last_number)
            if result and result[-1] != "taken":
                return ", ".join(result)
            await asyncio.sleep(0.1)
        return "The house did not answer. Nothing is confirmed"

    async def _look(self) -> str:
        """Return a table."""
        rows = [("THING", "REALLY", "REPORTS", "")]
        rows += [
            (key, _short(t["really"]), _short(t["reports"]), t["fault"] or "")
            for key, t in (await self.ha.look()).items()
        ]
        wide = [max(len(row[column]) for row in rows) for column in range(4)]
        lines = [
            "  ".join(text.ljust(w) for text, w in zip(row, wide, strict=True)).rstrip()
            for row in rows
        ]
        lines += ["", f"Internet: {self.wire.state}"]
        if record := self._record():
            line = "open" if self.app.is_line_open(record) else "closed"
            late = sum(bool(event.get("late")) for event in record.events)
            lines += [
                f"The app has {len(record.events)} events ({late} late, {record.lost} "
                f"lost), {len(record.devices)} devices, {len(record.alerts)} water "
                f"alerts. Line {line}. Ended: {record.ended or 'no'}"
            ]
            names = {d["id"]: d["name"] for d in record.devices.values()}
            for event in record.events[-8:]:
                what = event.get("value", event.get("outcome"))
                name = names.get(event["device"], "?")
                more = " late" if event.get("late") else ""
                more += f" {event['reason']}" if event.get("reason") else ""
                lines.append(f"  {event['seq']:>5}  {name}: {_short(what)}{more}")
        return "\n".join(lines)


def _short(value: Any) -> str:
    """Write a state on one line."""
    if value is None:
        return "no answer"
    if not isinstance(value, dict):
        return str(value)
    return " ".join(f"{k}={v}" for k, v in value.items() if v is not None) or "works"


def _fields(pairs: list[str]) -> dict[str, Any]:
    """Read name=value."""
    result: dict[str, Any] = {}
    for pair in pairs:
        name, sign, text = pair.partition("=")
        if not sign:
            raise ValueError(f"{pair} is not name=value")
        try:
            result[name] = json.loads(text)
        except ValueError:
            result[name] = text
    return result


def _command(words: list[str]) -> dict[str, Any]:
    """Read a button: light porch on, thermostat hallway 74, close_water water."""
    kind, thing, *rest = words
    if kind == "light":
        return {"thing": thing, "on": {"on": True, "off": False}[rest[0]]}
    if kind == "thermostat":
        numbers = [float(word) for word in rest]
        names = ("target",) if len(numbers) == 1 else ("low", "high")
        return {"thing": thing, "unit": "°F", **dict(zip(names, numbers, strict=True))}
    return {"thing": thing}


async def send_order(words: list[str]) -> int:
    """Pass an order on to the house that is running."""
    if not RUNNING.exists():
        print("The made-up house is not running. ./made-up-house start")  # noqa: T201
        return 1
    port = json.loads(RUNNING.read_text(encoding="utf-8"))["orders"]
    try:
        async with (
            aiohttp.ClientSession() as session,
            session.post(
                f"http://127.0.0.1:{port}/", json=words, timeout=None
            ) as answer,
        ):
            result = await answer.json()
    except aiohttp.ClientError:
        print("The made-up house does not answer")  # noqa: T201
        return 1
    print(result["text"])  # noqa: T201
    return 1 if result.get("wrong") else 0


def main() -> int:
    """Start the house, or pass on an order."""
    words = sys.argv[1:]
    if not words or words[0] in ("help", "-h", "--help"):
        print(HELP)  # noqa: T201
        return 0
    if words[0] != "start":
        return asyncio.run(send_order(words))
    parser = argparse.ArgumentParser(prog="./made-up-house start")
    parser.add_argument("--app", help="address of a real copy of the app")
    parser.add_argument("--code", help="code from that app")
    parser.add_argument("--by-hand", action="store_true", help="do not connect it")
    parser.add_argument("--new", action="store_true", help="a new house")
    parser.add_argument("--port", type=int, default=PORT, help="of Home Assistant")
    if RUNNING.exists():
        pid = json.loads(RUNNING.read_text(encoding="utf-8"))["pid"]
        with contextlib.suppress(ProcessLookupError):
            os.kill(pid, 0)
            print("It is running already. ./made-up-house stop")  # noqa: T201
            return 1
    asyncio.run(Play(parser.parse_args(words[1:])).run())
    return 0


if __name__ == "__main__":
    sys.exit(main())
