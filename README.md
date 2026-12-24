# Home Watch for Home Assistant

Lets the company that looks after your home while you are away see what you tick, and nothing else: a leak sensor, the
humidity, whether the power is on. If you tick it, they can also switch a light, set a thermostat within your limits,
or close the water.

You need a code from a company that uses [Home Watch](https://homewatch.wodu.cloud). Without a code this add-on does nothing.

## What the company can never do

| | |
|---|---|
| **Get into your Home Assistant** | They get no password and no key. Your house calls the app, the app cannot call your house |
| **See what you did not tick** | It is never sent. Nothing is ticked for you |
| **See your cameras** | You can let them see whether a camera works. Never a picture |
| **Know who is home** | Locks, doors, windows, movement and alarm systems are not in the list at all |
| **Open anything** | Garage doors, gates, locks and alarms cannot be moved. The water can be closed, never opened |
| **Overheat or freeze the house** | Your Home Assistant refuses every temperature outside the limits you set |
| **Use an old order** | An order is worth nothing after 30 seconds, or a second time |

All of this is checked inside your house, not in the app. So it also holds if somebody ever took over the app.

## Install

You need Home Assistant **2026.12.2** or newer. Earlier ones have a known security hole.

1. Open this link. It adds Home Watch to the Marketplace of your Home Assistant. Until it is in the standard catalog, the
   Marketplace asks you to connect a free GitHub account for this.

   [![Open your Home Assistant and add Home Watch to the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=wodumedia&repository=home-watch-home-assistant&category=integration)

2. Install it there, then restart Home Assistant.
3. Ask the company for a code, open this link and type it. A code is good for 10 minutes.

   [![Open your Home Assistant and set up Home Watch.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=home_watch)

4. Tick what they may see. On the next screen, tick what they may switch.

**Change your mind at any time:** Settings → Devices & services → Home Watch → Configure. To end it, choose Delete there: the key
is deleted, and the app removes your devices. You do not have to ask anybody.

Every order that is carried out is in the activity list of Home Assistant, as "Home Watch".

## Good to know

- **Without internet** the house keeps what happened for up to 7 days and sends it later. The company sees that your house is
  silent, and what was late.
- **A device that goes silent** is shown as not answering, never as fine. A device that never reports back, so that Home
  Assistant only assumes how it is, is not in the list.
- **A wall switch** can control anything, so switches are only in the list for makers whose switches are for lights (Lutron). For
  another one: open it in Home Assistant and set *Show as* to *Light*.
- **Philips Hue** is left out because of its terms, and so are groups, scenes and scripts. **Google Nest** readings are marked,
  and the app deletes them after 10 days.
- **Closing the water** counts only when the valve itself reports that it is closed. A leak kit that closes by itself keeps
  doing so without this add-on, and without internet.
- One Home Assistant can be connected to one company.

## For developers

[PROTOCOL.md](PROTOCOL.md) is the agreement between house and app: every message, signature and limit.
[protocol-vectors.json](protocol-vectors.json) has finished examples of the signatures.

**The made-up house** is a real Home Assistant with invented devices that can leak, go silent, get stuck and lie. It needs
[uv](https://docs.astral.sh/uv/) and nothing else:

```
./made-up-house start                        with a small stand-in for the app
./made-up-house start --app URL --code CODE  with a real copy of the app
./made-up-house help                         what you can make happen
```

It listens on your own computer only and does not look for real devices. For example:

```
./made-up-house leak kitchen_leak
./made-up-house internet off
./made-up-house lie water position=closed
./made-up-house power-cut 30
./made-up-house look
```

**The tests** cut the internet for 5 minutes, 2 hours, 3 days and 9 days, lose answers, set clocks wrong, restore old
backups, fill the disk and send orders that are old, doubled, forged or not allowed. The second line plays with the real
made-up house for two minutes:

```
./made-up-house test -n auto
./tools/try-made-up-house.sh
```

Something wrong? [Tell us](https://github.com/wodumedia/home-watch-home-assistant/issues). Please leave out names, addresses and codes. For a
security problem, use [a private report](https://github.com/wodumedia/home-watch-home-assistant/security/advisories/new).

[MIT license](LICENSE). Not made by Home Assistant, and not connected with the makers named here.
