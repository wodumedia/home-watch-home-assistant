# How a house talks to Home Watch

Version 1. This file is the agreement between the add-on in the house (this repository) and the Home Watch app.
Where code and this file differ, this file is right and the code is wrong.

**The house always calls, the app never does.** The app holds no key, no password and no address of the house. It can
only answer. Whoever takes over the app can at worst switch the lights that were ticked, move a ticked thermostat
within the limits set in the house, and close the water.

Words used here: the **house** is the add-on inside Home Assistant. A **device** is one thing that somebody ticked,
for example one leak sensor. The **office** is the company that uses the app.

## 1. Basics

- HTTPS only. The house refuses `http://` unless the address is the computer itself (`localhost`, `127.0.0.1`, `::1`).
  It checks the certificate and does not follow redirects.
- Every request is `POST` with a JSON body in UTF-8, to `<address>/houses/v1/<name>`.
- **Every time is a whole number: milliseconds since 1970-01-01 UTC.** No time zones, no text dates.
- Bytes are written as base64url without `=` at the end.
- Both sides ignore fields they do not know. The one exception is a command (section 7).
- Keys are Ed25519. Public keys are the 32 raw bytes, signatures the 64 raw bytes.
- [`protocol-vectors.json`](protocol-vectors.json) has finished examples of every signature. Both sides test against it.

| Name | What it is for | When |
|---|---|---|
| `pair` | connect a house | once |
| `now` | everything that is ticked, as it is at this moment | at the start, every 15 minutes, after an outage, after the ticks change, when the app asks |
| `events` | what changed, and what became of a command | at once |
| `alive` | sign of life | every minute |
| `line` | the open line on which the app hands over commands | always one waiting |
| `end` | the house ends the connection | once |

## 2. Signed requests

Every request carries five headers:

| Header | Content |
|---|---|
| `Home-Watch-Version` | `1` |
| `Home-Watch-House` | the house's id, or `-` when pairing |
| `Home-Watch-Time` | when it was signed |
| `Home-Watch-Once` | 16 random bytes, new for every request, also when the same body is sent again |
| `Home-Watch-Signature` | signature of the text below with the house's own key |

The signed text is these seven lines, joined with a single `\n`, nothing after the last one:

```
HW1-request
POST
/houses/v1/events
<Home-Watch-House>
<Home-Watch-Time>
<Home-Watch-Once>
<SHA-256 of the body bytes, lower-case hex>
```

The third line is the path exactly as the house called it, without the host.

**The app checks, in this order:** the house is known, the signature is right, the time is within 5 minutes of its own
clock, the once-number has not been used by this house in the last 11 minutes. Only then it reads the body.

## 3. What the app answers

A signed request that went well gets status 200 and at least:

```json
{"now": 1798124645123, "accepted_to": 1042, "send_now": false}
```

- `now`: the app's clock. The house corrects its own with it (section 8).
- `accepted_to`: the highest event number the app has from this house, `0` if none.
- `send_now`: `true` asks the house to send `now` once more, for example after the app restored a backup.

Anything else gets `{"error": "<word>", "now": <time>}`:

| Status | `error` | What the house does |
|---|---|---|
| 400 | `bad_message` | sends the events one by one; one that is refused alone is dropped and counted as lost |
| 401 | `clock` | takes over `now`, signs again, once |
| 401 | `used_before` | signs again with a new once-number, once |
| 401 | `bad_signature`, `unknown_house` | keeps everything, shows a repair notice in Home Assistant, tries again every hour. **It never deletes its key because of this** |
| 403 | `old_addon`, `old_home_assistant` | the same, the notice says what to update |
| 409 | `code_refused` | only when pairing |
| 410 | `ended` | see section 9. Only a signed `end` inside the answer deletes the key |
| 413 | `too_large` | sends half as many events |
| 429 | `slow_down` | waits as long as `Retry-After` says (seconds), at most an hour |
| 5xx, no answer, no internet | | tries again after 5, 10, 20, 40, then every 60 seconds, each a little uneven |

## 4. Pairing

1. The office asks for a code. The app makes **8 characters** from `0123456789ABCDEFGHJKMNPQRSTVWXYZ` (no I, L, O, U),
   shows them as `ABCD-EFGH`, keeps only a hash, and ties the code to one home. It is good for **10 minutes and one house**.
2. In the house somebody types the code. The house takes away spaces and dashes, makes it upper-case and reads `O` as `0`,
   `I` and `L` as `1`.
3. The house makes its own key pair. The private half never leaves Home Assistant.
4. `pair`, signed with the new key, `Home-Watch-House: -`:

```json
{"code": "ABCDEFGH", "public_key": "<32 bytes>", "addon": "1.0.0", "home_assistant": "2026.12.3"}
```

5. The app answers:

```json
{"house": "h_7Yq0…", "company": "Example Home Watch", "home": "Lakeside cottage",
 "key": {"id": "k1", "public_key": "<32 bytes>"}, "now": 1798124645123}
```

- `house` is new for every pairing: 8 to 64 characters from `A–Z a–z 0–9 _ -`. It is never used again, also not for the same home.
- `key` is the public half of the key the app signs commands with. The private half is kept outside the app's database.
  A house keeps the key it was given. A new signing key is for new pairings; the old one stays until its last house is gone.
- **The answer got lost?** The same code with the same public key gets the same answer again while the 10 minutes last. With
  another public key the code is used up.
- Wrong, used and expired codes all get `code_refused`, so nobody can find out by guessing which ones exist. The app
  allows 10 tries in 10 minutes per internet address.
- The person in the house sees `company` and `home` before ticking anything. A pairing that has not sent `now` within an
  hour was given up: the app removes it.

## 5. What is sent: `now`

```json
{
  "taken_at": 1798124645123,
  "addon": "1.0.0",
  "home_assistant": "2026.12.3",
  "limits": {"low": 60, "high": 82, "unit": "°F"},
  "devices": [
    {"id": "4f0c…", "kind": "water", "name": "Kitchen sink", "room": "Kitchen",
     "part_of": "91be…", "part_of_name": "Leak sensor 1", "maker": "Example", "model": "L-1",
     "may_switch": false, "answers": true, "since": 1798120000000, "value": {"wet": false}}
  ]
}
```

- This is the whole list. A device that is no longer in it was unticked: the app stops showing it and deletes its readings.
- `id` stays the same when somebody renames the device. It says nothing about the house.
- `part_of` is the same for all readings of one physical thing: leak, temperature and battery of one sensor.
- `room`, `part_of`, `part_of_name`, `maker`, `model` can be `null`.
- `answers: false` means Home Assistant gets nothing from the device. `value` is then `null`; the app shows its last
  value with its age. The same when Home Assistant only assumes the state, because the device never reports back.
- `since` is when `value` or `answers` last changed, as far as Home Assistant knows. A restart of Home Assistant can make it
  too late, never too early. If the app already has the same state with an earlier `since`, it keeps the earlier one.
- `may_switch: true`: the app may send commands for it. `limits` is `null` when no thermostat may be switched.
- `terms: "nest"` is there when the readings come from a Google Nest device. The app deletes them after 10 days and
  never uses them for a water or silence alert.
- Never sent: addresses, entity names, pictures, sound, places, who is home.

| `kind` | `value` | May be switched |
|---|---|---|
| `water` | `{"wet": true}` | no |
| `valve` | `{"position": "open"}` or `closed`, `opening`, `closing` | **close only** |
| `humidity` | `{"percent": 57}` | no |
| `temperature` | `{"degrees": 76.5, "unit": "°F"}` | no |
| `thermostat` | `{"degrees": 76, "percent": 55, "target": 78, "low": null, "high": null, "mode": "cool", "doing": "idle", "unit": "°F"}` | target |
| `garage`, `gate` | `{"position": "closed"}` or `open`, `opening`, `closing` | **never** |
| `light` | `{"on": true}` | on and off |
| `shade` | `{"position": "open", "percent": 40}`, `percent` can be `null` | no |
| `camera` | `{}`: working or not is `answers` | no |
| `battery` | `{"percent": 80}` or `{"low": true}` | no |
| `connection` | `{"connected": true}` | no |
| `power` | `{"on": true}` | no |

Locks, doors, windows, movement, alarm systems, smoke and gas detectors, scripts, scenes, groups and Philips Hue are not in
this list and are never sent.

## 6. What changed: `events`

```json
{"events": [
   {"seq": 1043, "kind": "reading", "at": 1798124645000, "device": "4f0c…", "answers": true, "value": {"wet": true}},
   {"seq": 1044, "kind": "result", "at": 1798124649000, "number": 17, "device": "a07d…", "outcome": "done", "reason": null}
 ],
 "lost": 0}
```

- `seq` counts up by at least 1 and is never used for something else. Events are sent oldest first, at most 200 in one
  request, at most 256 KB.
- The house keeps an event on its disk until the app has answered with an `accepted_to` at or above it. If an answer
  is lost, the same events come again: **the app ignores every `seq` at or below its own `accepted_to`.** A gap is not an error.
- The app answers with the highest `seq` it has read, also when it could not use one of them. It never leaves the house
  stuck on one bad event.
- A number is sent when it has moved enough: temperature 0.5 °F or 0.3 °C, humidity 1 point, battery 1 point. Everything
  else is sent at once. The exact number is in the next `now`.
- A device that keeps flipping gets 20 events in 10 minutes. After that its latest state follows once a minute.

**Without internet** the house keeps events for up to **7 days** and at most 50,000. `lost` says how many it had to
drop since the last request that got through.

`lost` counts once: when a request brings no `seq` that is new to the app, the app ignores its `lost` too.

**After an outage** the house sends `now` first, then the waiting events. An event sent more than 2 minutes after it
happened has `"late": true`.

- Events never replace what is newer: the app compares `at` with what it already has for that device.
- **A late event calls nobody.** What is wrong at this moment is in `now`: water that is wet there is an alert, however late the event about it.

**The app's restore.** If `accepted_to` is higher than any `seq` the house ever used (Home Assistant was put back from
an older backup), the house continues above it and renumbers what is waiting. If it is lower (the app was put back), the
house just goes on: gaps are allowed.

**The sign of life**, `alive`, goes out every minute, also when nothing happens:

```json
{"waiting": 0, "oldest": null, "running_since": 1798120000000}
```

- `waiting` is how many events still wait in the house, `oldest` the time of the first of them, or `null`.
- `running_since` is when the add-on started. A new value means that Home Assistant was restarted, or that the power was gone.
- Every correctly signed request is a sign of life, not only this one.

## 7. Commands: `line`

The house always has one request waiting:

```json
{"line": "<16 random bytes>", "open": true, "last_number": 16}
```

- **Opening:** with `"open": true` the app remembers `line` for this house, forgets the one before, and answers at once.
- **Waiting:** then the house asks with `"open": false` and the same `line`. The app answers as soon as there is a command, or
  after **25 seconds** with an empty list. The house asks again at once.
- After any failure, and after every start, the house opens a line with a new number.
- The answer has the three fields of section 3 and `"commands": [ … ]`, oldest first.
- A line that is not the current one gets an empty list at once and `"line_closed": true`. The house then waits 30 seconds and
  opens a new one.
- The app counts a line as open while a request waits, and for 10 seconds after one was answered. **If no line is
  open when somebody presses a button, the app makes no command.** It says that the house is not connected.

A command in the list:

```json
{"key": "k1", "payload": "<JSON as base64url>", "signature": "<64 bytes>"}
```

The signature is over the text `HW1-command` + `\n` + `payload`, with `payload` as it stands there. The app signs when the
person presses, not when it hands the command over. Inside `payload`:

```json
{"house": "h_7Yq0…", "line": "…", "number": 17, "issued": 1798124645123, "kind": "light", "device": "a07d…", "on": false}
```

| `kind` | Extra fields | What the house does |
|---|---|---|
| `light` | `device`, `on` | on or off, nothing else |
| `thermostat` | `device`, `unit`, and `target`, or `low` and `high` when the thermostat reports those two instead of a target | sets the temperature. It never changes the mode |
| `close_water` | `device` | closes the valve. **There is no command to open it** |
| `end` | none | ends the connection (section 9) |

`number` is higher than `last_number` and than every number the app used before for this house.

**The house checks, in this order.** The first that fails is the `reason`:

| Check | `reason` |
|---|---|
| signature, by the key from the pairing | `signature` |
| `house` is this house | `other_house` |
| `line` is the line that is open now | `line` |
| `number` is higher than the last one. It is written to disk **before** anything is done | `number` |
| not older than **30 seconds** | `old` |
| not more than 5 seconds in the future | `clock` |
| the kind is known and has exactly the fields above, no others | `bad_command` |
| the device is ticked for switching, and is still something that may be switched | `not_ticked` |
| the device answers | `not_answering` |
| the unit is the house's own | `unit` |
| the thermostat is not off, and the fields fit its mode | `mode` |
| the temperature is within the limits set in the house | `limits` |

What became of it comes back as events with `kind: "result"`:

| `outcome` | Meaning |
|---|---|
| `taken` | all checks passed, Home Assistant was told |
| `done` | the device itself reports the new state |
| `not_confirmed` | the device did not report it in time: light 15 seconds, thermostat 30, water 60 |
| `failed` | Home Assistant could not do it |
| `refused` | with one of the reasons above. `number` is `null` when the signature was wrong |

- **A command is carried out once or not at all.** The house never tries again, and neither does the app.
- No `taken` within 30 seconds: "The house did not answer. Nothing is confirmed."
- `close_water` without `done` within 60 seconds of pressing: an urgent issue, somebody goes to the house.

## 8. Clocks

The house measures the difference between its clock and the app's when it opens a line: `now` in the answer against the
middle of the time the answer took. It keeps that difference for the whole line and counts on with a clock that does
not jump. All times it sends and all ages it checks are corrected with it.

A clock that does not jump stands still while a computer sleeps, so an old command could look fresh when it wakes. When the
house notices that its two clocks have moved more than 2 seconds apart (it slept, or somebody set its clock), it refuses
what it was just handed with the reason `line`, closes the line and opens a new one.

So a command cannot be made younger later: a line that was opened with a wrong time refuses real commands, as too old or
as coming from the future.

## 9. Ending

**In the house:** somebody removes the add-on. The house sends `end` with `{"reason": "removed"}`, deletes its key, its ticks and
everything waiting. If it has no internet at that moment the app hears nothing and sees a silent house: the office ends it there.

**By the office or the owner, line open:** a command `end`. The house sends `end` with `{"reason": "asked"}` and deletes the same things.

**By the office or the owner, house offline:** the app stops accepting the house at once and keeps only its id, its public key and
the last command number. When the house calls again, correctly signed, it gets 410:

```json
{"error": "ended", "now": 1798124645123, "command": {"key": "k1", "payload": "…", "signature": "…"}}
```

The payload is an `end` signed at that moment, and its `line` is the `Home-Watch-Once` of the request it answers. **Without a right
signature the house deletes nothing**: a mistake in the app must not disconnect every house. It treats the answer like
`unknown_house`.

For `end` the house does not check `number`: it can only be carried out once.

## 10. Limits

| What | Limit |
|---|---|
| Body of a request | 256 KB |
| Devices per house | 300 |
| Names | 100 characters |
| Events in one request | 200 |
| Requests per house | the app may refuse more than 120 in a minute with `slow_down` |
| How long the house waits for an answer | 20 seconds; on a waiting `line` 40 |
| Oldest Home Assistant | 2026.12.2 (earlier ones have a known security hole) |

## 11. Changing this file

A new field may be added at any time. Anything that would make an older add-on or app misunderstand gets a new version: `/houses/v2/`, `HW2-`.
