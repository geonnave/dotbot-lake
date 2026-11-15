# dotbot-lake

A full [EDHOC](https://datatracker.ietf.org/doc/rfc9528/) handshake, computed by
[lakers](https://github.com/lake-rs/lakers) entirely on a
[DotBot](https://pydotbot.readthedocs.io/en/latest), inside the
[swarmit](https://github.com/DotBots/swarmit) TrustZone sandbox, flashed over the air.

`lakers-selftest` puts an EDHOC initiator and an EDHOC responder in the same image and
runs the handshake between them in RAM (a local loopback, no radio peer). Each run
checks that both sides derived the same PRK_out and the same OSCORE master secret and
salt, then reports the result, the message sizes and the handshake time over the swarm
log channel.

`lakers-initiator` (phase 2) runs a real two-party handshake: the robot is the EDHOC
Initiator, a computer is the Responder (`host/responder.py`, with
[lakers-python](https://pypi.org/project/lakers-python/)), and the EDHOC messages
travel over the mari radio link through the swarmit gateway.

This is a clean restart of the IETF 126 hackathon work in
[lakers-dotbot](https://github.com/geonnave/lakers-dotbot), on current lakers and
swarmit 0.12.0.

## Layout

| Path | What it is |
|---|---|
| `lakers-selftest/` | The sandbox app: initiator + responder loopback. |
| `lakers-initiator/` | The sandbox app: EDHOC initiator, talking to a host responder over mari. |
| `device-identity/` | Per-device EDHOC identity (P-256 key + CCS credential) derived from the robot's device id. Demo grade. |
| `lake-zone/` | The robot's charging-zone state machine, with the zone baked in from `zones.toml`. |
| `zones.toml` | The charging zone (mm, site frame) and the charger's allow list. |
| `host/` | `responder.py` (the host responder), `edhoc_frame.py` (framing + responder logic), `identity.py` (the host side of the per-device identity), `events.py` (live events for the web page), `zones.py` (the charger), `zone_sim.py` (offline zone run), `test_offline.py`, `test_zones.py`. |
| `server/` | The responder as a backend on the deploy server: `start`, `requirements.txt`, and links to the `host/` files. |
| `web/` | The live page, https://dotbot-lake.fedrecheski.com: `site/` (plain HTML, CSS, JS) and `build.py`. |
| `swarmit-nsc/` | Rust bindings to the swarmit non-secure-callable (NSC) veneers, plus the vendored import library `cmse_veneers.o` (swarmit 0.12.0). |
| `lakers/` | Git submodule, lake-rs/lakers pinned to `cac9ef7`. |
| `scripts/build.sh` | Build + objcopy to `<crate>.bin` (default `lakers-selftest`). |
| `scripts/verify-veneers.sh` | Check `cmse_veneers.o` against a swarmit bootloader release. |
| `dotbot.toml.example` | Swarm config template (copy to `dotbot.toml`). |

## Build

```sh
git clone --recurse-submodules <this-repo>    # or: git submodule update --init
rustup target add thumbv8m.main-none-eabihf   # toolchain 1.96.1 is pinned in rust-toolchain.toml
rustup component add llvm-tools
cargo install cargo-binutils                  # provides rust-objcopy
./scripts/build.sh                            # -> lakers-selftest.bin
./scripts/build.sh lakers-initiator           # -> lakers-initiator.bin
```

No SEGGER Embedded Studio and no arm-none-eabi-gcc are needed.

## Run on the robots

Needs a DotBot v3 running the swarmit 0.12.0 sandbox host firmware, an nRF5340-DK
running the mari gateway firmware, and the `dotbot` CLI from
[PyDotBot](https://pypi.org/project/pydotbot/) 0.34.

```sh
python3 -m venv .venv && .venv/bin/pip install pydotbot lakers-python   # brings swarmit 0.12.0
. .venv/bin/activate
cp dotbot.toml.example dotbot.toml                         # set conn + swarm_id

# One time, cabled (J-Link), only if the boards are not on swarmit 0.12.0 yet:
dotbot fw fetch
dotbot device flash mari-gateway --probe 10                # the DK
dotbot device flash swarmit-sandbox --probe 77             # each DotBot

# Over the air:
dotbot swarm status                                        # bots must be READY (bootloader)
dotbot swarm flash lakers-selftest.bin -y -s               # OTA + start
dotbot swarm monitor                                       # watch the EDHOC results
dotbot swarm stop                                          # back to bootloader before reflashing
```

Expected monitor output, repeating every ~0.5 s plus the handshake time:

```
lakers-selftest: EDHOC initiator+responder loopback
run 1: start
...
edhoc 1: OK m1=<len> m2=<len> m3=<len> m4=<len> t=<ms>ms
```

## Phase 2: robot initiator, host responder

The robot sends message_1 over the radio, the host answers with message_2, the robot
sends message_3 and the host confirms with message_4. Each EDHOC message rides in one
mari frame with a 3-byte header (`0xED`, message number, session byte), so both sides
ignore unrelated traffic and stale replies. The robot resends message_1 or message_3
when no reply comes within 3 s (up to 4 sends), and the host answers a resent message
with the reply it already computed. The robot runs a handshake only when asked: it
waits idle (LED blue) until the host sends it a trigger frame, which happens when
someone presses "Run handshake" or "Run all" on the live page (or with
`host/responder.py --auto SECONDS`). Its LED is purple during the handshake, then
green on success or red on failure until the next one.

```sh
python host/test_offline.py                         # host logic vs a local lakers-python initiator
cargo test -p device-identity --target x86_64-unknown-linux-gnu   # or your host triple
dotbot swarm stop                                   # if another app is running
dotbot swarm flash lakers-initiator.bin -y -s
python host/responder.py --auto 10 -d <robot address>   # terminal 1 (no -d: any robot)
dotbot swarm monitor                                # terminal 2
```

`host/responder.py` connects like `dotbot swarm`: it reads `conn` and `swarm_id`
from the same config files (`--conn` and `--swarm-id` override them). Expected output,
robot side (monitor) and host side:

```
hs 1 s=A7: trigger 4C
hs 1 s=A7: OK m1=37 m2=45 m3=28 m4=9 tx=1/1 t=<ms>ms cpu=<ms>ms key=8be685e2
35DDE85B43ECA461 s=A7: OK m1=37 m2=45 m3=28 m4=9 m1->m3 <ms> ms (host cpu <ms> ms, resent m1 x0) key=8be685e2 kid=35DDE85B43ECA461 pk=54f06044 bind=ok
```

`key` is the first 4 bytes of SHA-256 of the OSCORE master secret and salt both
sides derived: the two must match.

### Per-device identity

Each robot authenticates with its own key, derived from its hardware device id:
`kid` = the 8-byte device id, private key = HKDF-SHA256 of a master secret with the
kid as info, credential = a CCS holding the public key. The host recomputes the
credential from the kid it receives and rejects the handshake when the kid is not
the radio address the message came from. The master secret is a constant in this
repository, so this is a demo of per-device identities, not a secure provisioning
scheme. Details in `AGENTS.md`.

With it, message_3 is 28 bytes (19 with the shared test credential), and the robot
logs one line at boot:

```
identity: kid=35DDE85B43ECA461 pk=54f06044 derived in <ms>ms
```

The old shared test credential (images from before the per-device identity) is rejected.

## Live page and server backend

https://dotbot-lake.fedrecheski.com shows the swarm live: one DotBot drawing per robot seen, its LED colour
(off, blue idle, purple during a handshake, green on OK, red on failure), messages 1 to 4 travelling between the robot
and the server with their sizes, swarm stats, and per-robot details (time, robot and host cpu, key
fingerprint, resends, identity, history). The robots wait idle until someone presses "Run handshake" (in a
robot's details) or "Run all"; the buttons are open to every visitor and the server rate-limits them. "Replay
demo" plays 5 simulated robots, for showing it without hardware.

The responder runs on the deploy server (`server/`, a systemd service there), so a Mac only needs the
gateway bridge. On the Mac, with the gateway DK on USB:

```sh
dotbot run gateway -p <serial port of the DK> -m mqtts://mqtt.fedrecheski.com:8883
```

(the broker login comes from your `dotbot.toml` `[login]` or `DOTBOT_MQTT_USER` / `DOTBOT_MQTT_PASS`, as for
`dotbot swarm`). Flash and start the robot as above; the server answers every robot of swarm A001.

To run the responder on your own computer instead, stop the server's first (only one responder per
swarm), then start yours with `--publish` so the page still updates and its Run buttons still work:

```sh
ssh <admin>@<deploy-server> 'sudo systemctl stop app-worker@dotbot-lake'
python host/responder.py --publish                  # conn and swarm_id from dotbot.toml
ssh <admin>@<deploy-server> 'sudo systemctl start app-worker@dotbot-lake'   # afterwards, back to the server
```

`--publish` sends the robot address, session, message sizes, timings, the 4-byte key fingerprint and the
raw frames of every message (`host/events.py`). The derived secrets go out only with `--publish-secrets`;
`-v` prints them locally.

### Taking turns (shared lock)

So a room can share the robots, the page and the responder keep a turn lock (`host/turnlock.py`). Each page
picks a random client id and an anonymous name ("Otter 42"), says `{"cmd": "hello", "cid", "name"}` on
`dotbot-lake/<swarm>/cmd` when it connects and every 30 s, and leaves an MQTT will `{"cmd": "bye", "cid"}`
there (keepalive 5 s, so a dropped phone leaves in about 5 to 8 s; a viewer silent for 75 s is dropped
anyway). The responder publishes the retained state on `dotbot-lake/<swarm>/lock`
(`{viewers, holder: {cid, name, expires}, queue: [{cid, name}]}`).

- One viewer: free mode, no lock, the buttons and dragging work as before.
- Two or more: "Grab the lock" takes it if free, else joins the queue. The holder gets one action (one Run,
  one Run all, or one map drag, counted on the drop); after it, or 20 s without one, the lock passes to the
  next in the queue. Commands from anyone else are dropped and the sender gets "not your turn"
  (`dotbot-lake/<swarm>/lockev`).

The page is public with no login, so a client id can be spoofed: the lock is a courtesy for a demo, not access
control. The responder's rate limits (above, and for setpos) stay the real protection.

### Sequence view

The page's "Swarm | Sequence" switch replaces the swarm with a sequence diagram of one robot's latest
LAKE handshake, live: two lifelines (the robot, U / Initiator, and the server, Responder), one arrow per
frame as it travels, with its relative time and every byte in hex, grouped by EDHOC field after CBOR
decoding (the frame header `[0xED, kind, session]`; message_1 METHOD, SUITES_I, G_X, C_I and EAD_1 if
present; message_2 G_Y and CIPHERTEXT_2; CIPHERTEXT_3; CIPHERTEXT_4). Resends are marked, robot log lines
appear on the robot's side, and the result block shows PRK_out, the OSCORE master secret and salt, the
key fingerprint, kid, pk and the timings. A robot picker switches robots; the URL keeps the choice
(`#sequence-35DDE85B43ECA461`), so a link opens straight on it. Replay demo shows it too, with one recorded
sample handshake, labelled DEMO.

**About publishing the secrets.** The demo deployment runs with `PUBLISH_SECRETS=1` in the backend's
`worker.env` (`--publish-secrets`), so anyone with the page sees PRK_out and the OSCORE master secret and
salt of every handshake. That is acceptable only because the keys are demo grade: the responder uses the
public RFC 9529-style test key, and every robot key derives from a constant in this repository, so anyone
could compute these values anyway. Once real keys are used (for example ELA with a real W), the view must
stop exposing secrets: remove `PUBLISH_SECRETS` from `worker.env` and restart the backend. The raw messages
can stay; they travel over the radio in clear.

## Charging zone (milestone 1, robots carried by hand)

The next demo (`plan-zones.html`): a robot may charge only inside the charging zone.
Carried to the zone's line, it authenticates to the charger with LAKE (EDHOC, RFC
9528); the charger checks its device id against the allow list in `zones.toml` and,
if it is on it, opens a charging session billed to that robot.

- LED: blue outside, purple while asking, green with a session open, red when
  refused. Carried back out, the robot closes the session and turns blue.
- The robot uses its own Lighthouse (LH2) position, in mm in the site frame. It
  needs a calibration; without one the zone logic stays off and the robot only runs
  a handshake on a Run trigger, as before.
- The charger also watches the position every robot's secure firmware reports once a
  second, and flags any robot inside the zone without a session as an intrusion.
- The zone rectangle is built into the firmware from `zones.toml`; the allow list is
  read by the charger when it starts.

On hardware since 15 Nov 2026 with **simulated positions** (the robots are not calibrated
yet): the server backend runs the charger, and the live page's **Map** layout draws the arena
and the charging station from `zones.toml`. Drag a robot onto the station and the real robot
runs the LAKE handshake with the real charger:

- 35DDE85B43ECA461 and 4E28D141EC178D1B are on the allow list: purple, then green, and a
  charging session opens, billed to the robot's kid. Dragged out, the session closes and a
  billing record is written (`billing.jsonl` next to the backend's `worker.env`).
- 58C2998D93247C0C is not: purple, then red, "refused"; left inside, it is flagged as an
  intrusion after 3 s.
- Run handshake still works outside the station; inside, the robot ignores it.

### Simulated and real positions

A drag publishes `{"cmd": "setpos", "target": <dev>, "x": mm, "y": mm}`; the backend sends
the robot `[0xED, 0x13, x, y]` (at most one frame per robot per 0.4 s, the latest wins) and
publishes the position at once, marked `pos_src: "sim"`. The robot feeds it to the same zone
logic as a Lighthouse fix and logs `pos x=.. y=.. (sim)`. The real position always wins: a
robot with an LH2 fix younger than 2 s ignores simulated ones, the backend stops sending them
once the robot's STATUS frames carry a position, and the page shows that robot as `LH2` and
not draggable. A simulated position expires on the robot 30 s after its last frame; the backend
resends it every 10 s while it holds it. The page says when positions are simulated.

### With Lighthouse

1. Two LH2 base stations in view of the arena; run the calibration in the c405-arena frame
   (`dotbot swarm calibrate-lh2 collect --site c405-arena ...`, then `push` with the robots
   stopped, see `AGENTS.md`), then `dotbot swarm start`.
2. Check that each robot logs `pos x=.. y=.. seq=.. (lh2)` (`dotbot swarm monitor`) and that
   the page shows it with an `LH2` tag at the right place. The field and the station are in
   mm in that frame (`zones.toml`): if the station is not where the robots read it, change
   the rectangle there, rebuild and reflash (it is baked into the firmware), and redeploy
   the backend.
3. Carry robots in and out by hand. No reflash is needed to go from simulated to real
   positions.

Tests:

```sh
cargo test -p lake-zone --target x86_64-unknown-linux-gnu   # zone logic and sim / LH2 merge
python host/test_zones.py                                   # charger, setpos, page state
python host/zone_sim.py                                     # the whole story, simulated positions
./scripts/build.sh lakers-initiator                         # the robot image, zones included
```

## Next steps

1. Charging zone with real Lighthouse positions: calibrate, carry robots in and out.
2. Moving robots (plan-zones step 5), then ELA.

## Credits

- [lakers](https://github.com/lake-rs/lakers) (BSD-3-Clause, Inria), as a git submodule.
- `swarmit-nsc/cmse_veneers.o` is `sample/cmse_implib.a` from
  [DotBots/swarmit](https://github.com/DotBots/swarmit) 0.12.0 (BSD-3-Clause, Inria).

## License

BSD-3-Clause. See [LICENSE](LICENSE).
