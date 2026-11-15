# dotbot-lake - agent guide

Runs [lakers](https://github.com/lake-rs/lakers) (Rust EDHOC, RFC 9528) on a DotBot
(nRF5340 app core) inside the swarmit TrustZone sandbox, deployed over the air.
`README.md` is the human overview; this file holds the details that are easy to get
wrong.

## Layout

```
dotbot-lake/
├── lakers-selftest/     sandbox app: EDHOC initiator + responder loopback in one image
├── lakers-initiator/    sandbox app: EDHOC initiator, host responder over mari (phase 2)
├── device-identity/     no_std: per-device P-256 key + CCS from the device id (demo grade)
├── lake-zone/           no_std: charging-zone state machine; build.rs bakes [zones.charger] from zones.toml
├── zones.toml           charging zones (mm, site frame) and the charger's allow list
├── host/                responder.py (lakers-python responder), edhoc_frame.py, identity.py, events.py,
│                        zones.py (the charger), simpos.py (simulated positions), zone_sim.py,
│                        test_offline.py, test_zones.py
├── server/              the responder as a deploy-server backend: start, requirements.txt, links to host/
├── web/                 live page (site/: index.html, app.js, style.css; build.py)
├── swarmit-nsc/         extern "C" bindings + vendored NSC import library (cmse_veneers.o)
├── lakers/              git submodule, lake-rs/lakers pinned to cac9ef7 (main, 2026-11-13)
├── scripts/build.sh     cargo build -p <crate> --release + rust-objcopy -> <crate>.bin
├── scripts/verify-veneers.sh   compare cmse_veneers.o with a swarmit release map
├── dotbot.toml.example  swarm config template (dotbot.toml is gitignored)
└── .venv/               pydotbot from PyPI (gitignored)
```

## Toolchain

- `device-identity` is a plain no_std library, so its tests run on the host:
  `cargo test -p device-identity --target $(rustc -vV | sed -n 's/host: //p')`
  (the default target in `.cargo/config.toml` is the thumb one).
- `rust-toolchain.toml` pins stable **1.96.1**, the same release lakers pins, with
  target `thumbv8m.main-none-eabihf` and `llvm-tools`. No nightly is needed.
- `rust-objcopy` comes from `cargo install cargo-binutils`; `arm-none-eabi-objcopy`
  is an equivalent fallback.
- Host Python: `.venv` with `pip install pydotbot lakers-python` (0.34.0 and 0.6.2).
  pydotbot pulls `swarmit` 0.12.0, which provides the `dotbot swarm ...` commands.
  pydotbot flashes the swarmit firmware release whose tag equals the installed
  `swarmit` package version.

## Build

```sh
./scripts/build.sh                      # -> lakers-selftest.bin (about 48 KB)
./scripts/build.sh lakers-initiator     # -> lakers-initiator.bin (about 50 KB)
```

- Always build with **`-p <crate>`** (the script does). A workspace-wide build can
  unify features and enable `cortex-m-rt/device`, which then demands a PAC interrupt
  table this no-PAC app does not have.
- Each app crate's `build.rs` copies `memory.x`, writes an **empty `device.x`** (so
  cortex-m-rt's `INCLUDE device.x` resolves) and passes `-Tlink.x`. Linker args live
  per crate, not in `.cargo/config.toml`.
- `lakers-selftest` uses no device interrupt (cortex-m-rt without `device`: all IRQs
  go to DefaultHandler). `lakers-initiator` needs IPC_IRQn (42) for the downlink and
  SPIM4 (10) for LH2, so it enables cortex-m-rt's `device` feature and defines
  `__INTERRUPTS` itself (`src/rx.rs`, 69 entries: SPIM4 at 10, IPC at 42, every other
  one `UnhandledIrq`, which disables that IRQ and returns). This is why a
  workspace-wide build breaks `lakers-selftest`.
- `lake-zone/build.rs` reads `zones.toml` (the `toml` crate, build dependency only):
  editing the zone rectangle or margins rebuilds the firmware; the allow list is
  host-only.

## Sandbox memory map and ABI (swarmit 0.12.0)

- **Image**: a bare Cortex-M image at flash `0x10000`, no header. The bootloader reads
  word 0 as MSP and word 1 as the reset vector, sets `VTOR_NS` and jumps. Check with
  `xxd -l 8 lakers-selftest.bin`: MSP `0x20040000`, reset vector in `0x1xxxx` with
  the Thumb bit set.
- **RAM**: `0x20020000`, 128 KiB (the swarmit sample's `RAM1`). Secure RAM is the
  first 32 KiB.
- **NSC veneers**: 16 entry points at `0xFF00-0xFF78` (8 bytes apart, `SG` + branch).
  They are declared in swarmit `device/bootloader/Source/cmse_implib.h`.
  `swarmit-nsc` binds 14: the 11 with scalar or byte-buffer arguments, plus
  `localization_get_position`, `localization_get_fix` and `localization_handle_isr`
  (`Position2d` = `position_2d_t`, two `u32` mm, 4-byte aligned). `get_raw_counts`
  and `get_lines` are not bound: raw counts start LH2 even without a calibration and
  consume the sweeps the solver needs.
- **The veneer addresses depend on the bootloader build.** Between the July 2026
  bootloader and 0.12.0 they shifted (new veneers were inserted in the middle):
  `log_data` moved from `0xFF28` to `0xFF30` and `init_rng` from `0xFF48` to
  `0xFF60`. An app linked against the wrong import library calls the wrong secure
  function. When swarmit is bumped, run `scripts/verify-veneers.sh <tag>`; on a
  mismatch, replace `swarmit-nsc/cmse_veneers.o` with `sample/cmse_implib.a` from
  that swarmit tag.
- `cmse_veneers.o` is a bare ELF object (SES names it `.a`, it is not an archive).
  `swarmit-nsc/build.rs` wraps it in a real ar archive and links it `whole-archive`.
- **Watchdog**: WDT0 is 1 s and is fed only by `swarmit_keep_alive`. Call it at least
  once per second; the self-test brackets every EDHOC step with it.
- **RNG**: `swarmit_read_rng` returns one byte from the network core and was seen to
  stall under load. Call it once at boot to seed a ChaCha20 DRBG, never in a loop.
- **Log**: `swarmit_log_data` drops (does not truncate) lines over 127 bytes;
  `swarmit_nsc::log_data` truncates to 127 first. Call log and position veneers from
  thread context only (they take a mutex).
- Every pointer passed to a veneer must point into non-secure memory, or the call
  silently does nothing.
- **TIMER0** is non-secure in the sandbox (`0x4000F000`); the self-test runs it at
  1 MHz to time each handshake. The reported `t=` includes the trace log calls.

## Data path between a sandbox app and the host (swarmit 0.12.0)

Refs are to the swarmit 0.12.0 tree and the installed Python packages.

- **Uplink.** `swarmit_send_raw_data(ptr, len)` (`device/bootloader/Source/cmse_implib.c:72`)
  copies the bytes into `ipc_shared_data.tx_pdu` and asks the network core to send
  them (`device/bootloader/Source/mari.c:36`). The network core sends them as the
  mari payload with `next_proto = DOTBOT_APP` (0x11) while the app runs, and drops
  them when the node has not joined (`device/network_core/Source/main.c:633-646`).
  `swarmit_send_data_packet` is the same with a `[0x10, len]` header
  (`cmse_implib.c:60`). On the host, the frame arrives as a marilib `NODE_DATA` event
  (MQTT topic `/mari/<swarm_id>/to_cloud`, `marilib/marilib_cloud.py:201`), with
  `header.source` = the robot address. **swarmit's own controller drops it**: it keeps
  only `next_proto == SWARMIT_TESTBED` (`swarmit/testbed/adapter.py:220`), so
  `dotbot swarm monitor` never shows app data. Read it with marilib directly, as
  `host/responder.py` does.
- **Downlink.** The host sends a mari frame to the robot address
  (`MarilibCloud.send_frame`; the edge forwards it, re-labelled `next_proto` UNKNOWN,
  `marilib/marilib_edge.py:214`). On the robot, the network core's `_handle_packet`
  (`device/network_core/Source/main.c:118`) passes to the app every payload that is
  not a swarmit control type (first byte 0x80-0x8F, 0xA3, or the metrics probe), is
  for this node or broadcast, and arrives while the app runs; it copies it into
  `ipc_shared_data.rx_pdu` and raises IPC channel 1, RADIO_RX (`main.c:663-675`).
  The bootloader retargets IPC_IRQn to the non-secure world just before it jumps to
  the app (`device/bootloader/Source/main.c:417`), so the app's own `IPC_IRQHandler`
  runs and calls the `swarmit_ipc_isr(cb)` veneer, which clears the event and calls
  `cb(rx_pdu.buffer, rx_pdu.length)` (`cmse_implib.c:79`). The swarmit C sample does
  exactly this (`sample/Source/main.c:79`). `dotbot swarm message TEXT` uses the same
  path with a `[0xA0, len, text]` payload. The callback runs in handler mode: copy
  and return, no log or position veneer there.
- One RX buffer only: the network core overwrites `rx_pdu` on the next frame, so the
  callback must copy it out. `lakers-initiator` keeps a 4-slot queue.
- The IPC handler only clears RADIO_RX. If the network core ever raised another IPC
  channel the bootloader enabled (OTA, START, SOC_RESET, calibration) while the app
  runs, the interrupt would stay pending and starve the app until WDT0 resets it. The
  network core gates those on the app not running, so this should not happen.
- Pace uplinks: at most one per `swarmit_get_min_tx_interval_us()` (the slotframe).
  Log lines are uplinks too (the network core sends them as `SWRMT_MSG_LOG_EVENT`).

## Phase 2: lakers-initiator and host/responder.py

- Frame, both directions, as the whole mari payload: `[0xED, kind, session, msg]`.
  `kind` 1-4 = message_1-4, 0x0F = error (one code byte), 0x10 = trigger (host to
  robot, `[0xED, 0x10, nonce]`: run one handshake now). `session` is a robot-chosen
  byte, new for every handshake; in a trigger the same byte is a host-chosen nonce. 0xED is outside every first byte the network core
  claims. Defined in `lakers-initiator/src/frame.rs` and `host/edhoc_frame.py`; keep
  them in sync.
- Robot: waits until joined, logs its boot and `identity:` lines once, then waits
  idle for a trigger (keep_alive keeps running). A trigger whose nonce equals the last
  one it acted on is ignored, and so is one that arrives during a handshake (the RX
  queue is drained afterwards). On a trigger: log `hs N s=XX: trigger NN`,
  message_1, wait 3 s for message_2, resend up to 4 times; message_3, same for
  message_4; log the result. message_4 is kept: it is the host's key confirmation and
  the only acknowledgement of message_3. LED (plain GPIO on the RGB pins P0.22 red,
  P0.23 green, P1.05 blue, which the bootloader leaves non-secure): off while not
  joined, blue idle before the first handshake, purple running (red + blue; yellow until 6f33195), then green OK or red
  failed, held until the next trigger.
- Triggers: `edhoc_frame.Triggers` turns a page command (`dotbot-lake/<swarm>/cmd`,
  `{"cmd": "handshake", "target": "<dev>" | "all"}`) into trigger frames: unicast, or
  for "all" a mari broadcast plus a unicast copy to every known robot, all with the
  same nonce (so a robot runs once). Rate limits, since the page's buttons are open to
  everyone: 1 per robot per 2 s, 1 "all" per 5 s, 10 commands per 10 s. Without the
  page, `responder.py --auto SECONDS` triggers every known robot (or `-d`) itself.
- Host: answers each message_1 / message_3 unicast to the sender, caches message_2 /
  message_4 per (robot, session) so a retransmission gets the same reply.
- Both sides report `key=` = the first 4 bytes of SHA-256(OSCORE master secret ||
  salt), so the robot log and the host output can be compared.
- Credentials: CRED_R is the RFC 9529-style test credential, as in `lakers-selftest`;
  CRED_I is the robot's own, derived from its device id (next section). Both by
  reference.
- `host/test_offline.py` runs the host logic against a lakers-python Initiator, no
  radio. It does not exercise the Rust initiator; that interop (lakers `cac9ef7` vs
  lakers-python 0.6.2) was checked once with a throwaway native harness,
  again for the per-device identity (Rust initiator with `device-identity` vs
  `ResponderSessions`, three device ids, plus a kid / address mismatch rejected).

Checks after a build:

```sh
xxd -l 8 lakers-initiator.bin            # MSP 0x20040000, reset 0x1xxxx odd
xxd -s 0xE8 -l 4 lakers-initiator.bin    # IRQ 42 (IPC) = address of IPC, odd
xxd -s 0x68 -l 4 lakers-initiator.bin    # IRQ 10 (SPIM4) = address of SPIM4, odd
rust-nm target/thumbv8m.main-none-eabihf/release/lakers-initiator | grep -E ' (IPC|SPIM4|UnhandledIrq|swarmit_\w+)$'
rust-objdump -d --no-show-raw-insn target/thumbv8m.main-none-eabihf/release/lakers-initiator \
  | grep -oE '\sb[a-z.]*\s+0xff[0-9a-f]{2}' | sort | uniq -c   # veneer call sites
./scripts/verify-veneers.sh              # import library == release map
```

## Live page, events and the server backend

- `responder.py --publish` publishes on the broker it already uses: `dotbot-lake/<swarm>/events` (one
  JSON object per step: m1..m4, resend, ok, fail, plus robot_ok / robot_resend / robot_fail parsed from
  the robots' swarmit log lines, which the responder also reads), `.../last` (retained, last finished
  handshake) and `.../responder` (retained, `{"online": ...}`, the LWT sets it false). `<swarm>` is
  swarm_id in lower case. `events.clean()` keeps a closed list of keys and keeps `key` at 4 bytes. `x`, `y`
  (LH2 metres) are allowed for the map.
- Every message event carries its whole frame, header included: `frame` (hex) and `dir` (`up` robot to
  host, `down` host to robot), on m1..m4, trigger, and a fail that sent or got an error frame; a `resend`
  carries the repeated frame and the cached `reply`. The page decodes them (a small CBOR decoder in
  `app.js`) for the Sequence view. `.../seq/<dev>` (retained) holds every event of the robot's last
  handshake, so a page opened later can draw it (`events.Sequences`).
- **Secrets, one switch.** `responder.py --publish-secrets` (server: `PUBLISH_SECRETS=1` in `worker.env`,
  read by `server/start`) adds `prk_out`, `oscore_secret` and `oscore_salt` to the `ok` event. Both
  `ResponderSessions(publish_secrets=)` and `clean(secrets=)` gate them, so without the flag they never
  leave the host. **On for the demo deployment only because every key is public demo material** (the
  RFC 9529-style CRED_R key, robot keys from `DEMO_MASTER`). Turn it off (remove `PUBLISH_SECRETS`) before
  any real key is used, for example ELA with a real W. Without `--publish`, secrets are printed only with `-v`.
- The responder also reads `.../cmd` (Run commands, above), publishes `trigger` and the robots'
  `robot_trigger` / `robot_id` lines as events, retains `.../last/<dev>` (every robot's last result,
  for a page that opens later) and `.../robots` (the robots it knows: in the gateway's node list or
  heard within 120 s, with kid, pk and derive_ms from their `identity:` line).
- Credentials for a robot come from `responder_credentials(src, id_cred_i)` in `edhoc_frame.py`, which
  resolves the per-device identity (`host/identity.py`, next section). The `ok` event, and a `fail` at
  message_3, carry the identity: `kid`, `pk` (4-byte public key fingerprint) and `bind` (`ok` = kid equals
  the radio address, `mismatch`, `off` with `--no-bind`, `unknown` for any other ID_CRED_I, rejected).
- Backend flags go in `RESPONDER_ARGS` in `worker.env` on the server (for example `-d <robot address>`),
  then `sudo systemctl restart app-worker@dotbot-lake`.
- `responder.py` runs without pydotbot when `--conn`, `--swarm-id` and `DOTBOT_MQTT_USER` /
  `DOTBOT_MQTT_PASS` are given (the server has no pydotbot: it pulls pygame, which has no aarch64 wheel
  for the server's Python 3.14). `server/requirements.txt` pins what it needs instead.
- The backend: geo-apps `infra/` runs `server/start` as `app-worker@dotbot-lake` on the deploy VPS (MQTT
  user `dotbot`, config in `/srv/apps-data/dotbot-lake/worker.env` there, swarm A001). geo-apps
  `infra/RUNBOOK.md`, sections "App workers" and "dotbot-lake". The broker has exactly two users:
  `dotbot` (Geo's login; the backend uses it too) and `lake-web` (the page: read `dotbot-lake/#`,
  write `dotbot-lake/+/cmd`). Deploy from geo-apps:
  `infra/deploy.sh dotbot-lake --prod` (page + backend) or `--worker` (backend only).
- Only one responder may answer a swarm: stop the backend before running `host/responder.py` against
  the same swarm (`ssh <admin>@<deploy-server> 'sudo systemctl stop app-worker@dotbot-lake'`).
- `web/site/app.js` keeps all text and settings in the `APP` object. The robot drawing is a port of
  PyDotBot console-web `BotGlyph.tsx` (board level) with the dotbot-v3 record from PyDotBot
  `dotbot/robots.py`; colours follow its `tokens.css`. Layout: `gridLayout` (fallback, tuned for 1 to 5
  robots) and `mapLayout` (by `x`, `y`; the Map button is enabled once a robot reports a position).
- Views: "Swarm" (the stage) and "Sequence" (`renderSeqView`: one robot's latest handshake as two
  lifelines with every frame decoded by EDHOC field, resends marked, then the derived values). The
  URL hash keeps the view and robot (`#sequence-<16 hex digits>`); without a robot it opens on the one
  of the most recent handshake and pins it. A robot's details sheet stays a summary plus a link to it.
  Live arrows are spaced `seqStepMs` apart so m1 and m2 (2 ms apart on the host) read in order.
  Replay demo uses `APP.demo.sample` (one recorded lakers-python handshake), labelled DEMO.
- Test the page: `python3 web/build.py --out /tmp/site`, serve it, open `?demo=1` (no broker needed), at
  360 and 390 px and desktop.

## Per-device identity

Each robot has its own EDHOC identity, derived from its 64-bit device id, so the
host can tell robots apart cryptographically and bind each identity to the radio
address it comes from.

- **Demo grade.** Every private key is derived from `DEMO_MASTER`, a constant in
  this repository: anyone with the source can compute any robot's private key.
  It gives distinct, stable identities with no provisioning step; it is not key
  management.
- **Derivation** (`device-identity/src/lib.rs`, mirrored by `host/identity.py`):
  `kid` = device id as 8 bytes big-endian; `sk` = HKDF-SHA256(salt =
  `"dotbot-lake demo v1"`, IKM = `DEMO_MASTER`, info = `kid`, L = 32), retried with
  info = `kid || counter` (1, 2, ...) if the result is 0 or not below the P-256
  order; `pk` = `sk * G`. CRED_I is a CCS shaped like the RFC 9529-style test
  CRED_I (107 bytes), subject = the device id in 16 uppercase hex digits, kid = the
  8-byte device id.
- **kid by reference.** lakers `cac9ef7` keeps kids up to 16 bytes (`BufferKid`)
  and parses ID_CRED bstr kids up to 23 bytes; lakers-python 0.6.2 compares the
  full `{4: kid}` map. message_3 grows from 19 to 28 bytes (8 more kid bytes, and
  the ciphertext now needs a 2-byte bstr header); well within the 234-byte mari
  payload.
- **Robot.** `lakers-initiator` derives the identity at boot, after seeding its
  DRBG, with `keep_alive` around the scalar multiplication (on the order of 100 ms;
  WDT0 is 1 s). After joining it logs
  `identity: kid=<device id> pk=<first 4 bytes of x> derived in <ms>ms`.
- **Host.** `host/identity.py` recomputes CRED_I from the kid in ID_CRED_I and
  rejects message_3 (error frame, code 3) when the kid differs from the mari
  source address of the frame (`header.source`). The kid and the address are
  compared as the same 64-bit integer: the robot reads it from the
  `swarmit_read_device_id` veneer (app-core FICR), the host gets it from the mari
  header, which the network core fills with its own FICR device id. Checked on
  hardware (15 Nov 2026, robots 35DDE85B43ECA461 and 58C2998D93247C0C): the two are
  equal, and the host answers with `bind=ok`. `--no-bind` skips the check (debug).
- **Measured** (15 Nov 2026, 2 robots): identity derived at boot in 96 ms on both;
  message_3 28 B; pk `54f06044` and `76f1fc95`.
- **No legacy credential.** The shared test CRED_I (kid `0x2B`) of pre-identity images is
  rejected (the `--legacy-cred` transition flag was removed on 15 Nov 2026, once every robot
  ran the per-device image).
- **Cross-check.** `device-identity` has known-answer tests (public key x for three
  device ids, the full CCS of one); `host/test_offline.py` asserts the same values
  from `host/identity.py`. Run the Rust side on the host:
  `cargo test -p device-identity --target <host triple>`.

## Charging zone, milestone 1 (robots carried by hand)

Plan: `plan-zones.html`. On hardware since 15 Nov 2026 with simulated positions (next
section); not yet with real Lighthouse positions.

- **IRQ audit (swarmit 0.12.0 `device/bootloader/Source/main.c`).** Before jumping to
  the app the bootloader retargets to the non-secure world the 27 IRQs of
  `setup_ns_user` (`:208-234`: I2S0, PDM0, EGU0-5, PWM0-3, QDEC0-1, QSPI, RTC0-1,
  SERIAL0-3, TIMER0-1, USBD, USBREGULATOR, GPIOTE0-1) and then IPC and SPIM4
  (`:417-418`). The app starts after a soft reset, so the NVIC and the peripherals'
  INTEN are clear; in that path the bootloader enables only IPC (`:321`) and, when a
  calibration is loaded (`_load_calibration`, `:412`), SPIM4 through the LH2 driver
  (DotBot-libs `228ce9a`, the swarmit pin, `bsp/nrf/lh2_default.c:680`). The LH2
  driver's other interrupt, TIMER2, stays secure (`lh2_default.c` `LH2_TIMER_DEV 2`,
  not retargeted); its GPIOTE0 use has no INTEN (PPI only). So only IPC (42) and
  SPIM4 (10) can reach the app unasked; both are handled, and every other entry
  goes to `UnhandledIrq` (disable and return, logged as `irq: unexpected IRQ n
  disabled`) instead of cortex-m-rt's looping DefaultHandler.
- **Position.** `swarmit_nsc::get_fix()` returns `(sequence, Position2d)`: mm in the
  calibration's site frame. The solve runs inside `swarmit_keep_alive`
  (`cmse_implib.c:41-57`) on sweeps the SPIM4 handler queued (`:155-161`): no keep_alive,
  no new fix. The sequence is 0 until the first solve and advances by one per solve;
  the shared position reads (0, 0) before any fix (swarmit's controller treats (0, 0)
  as no fix too). lakers-initiator calls keep_alive every 100 ms and reads the fix
  every 100 ms in its idle loop; it logs `pos x=.. y=.. seq=..` at most once a second,
  only for a new fix. During a handshake the fix is not read (the robot is stopped).
- **Robot state machine** (`lake-zone`, unit-tested on the host): NO_FIX (zone logic
  off, Run triggers only) -> FREE (blue) -> 3 fresh fixes inside rect + margin ->
  REQUESTING (purple, LAKE handshake) -> AUTHORIZED (green, session open) or REFUSED
  (red; also when the charger does not answer) -> 3 fresh fixes outside rect + margin
  + hysteresis -> FREE. Only fresh fixes count (new sequence). Losing the fix keeps
  the state. Run triggers are ignored while AUTHORIZED or REFUSED.
- **Zone shipping: at build time.** `lake-zone/build.rs` bakes `[zones.charger]` (id,
  rect, margin_mm, hysteresis_mm) into `CHARGER`. One zone in the firmware. A downlink
  zone frame is not needed while the zone is fixed for a demo.
- **Zone id: in the framing, not in EAD.** `[0xED, 0x11, session, zone id, message_1]`
  replaces the message_1 frame of a zone request; message_2 to message_4 are as
  usual. `[0xED, 0x12, session, zone id]` is the robot's "left the zone". Plain LAKE
  stage 1 needs no EAD, RFC 9528 has no private-use EAD label range, and the
  decision rests on the authenticated kid, not on the zone byte. With ELA the
  request goes into EAD_1.
- **Charger (`host/zones.py`).** `Charger` wraps `ResponderSessions` without editing
  it: it rewrites a zone message_1 to a plain one, and at message_3 its hook on
  `sessions.credentials` refuses a kid not on the zone's allow list (the robot gets
  the usual message_3 error frame, no message_4). On message_4 it opens a session
  billed to the kid; `0x12` or the STATUS position (outside rect + margin +
  hysteresis for 5 s) closes it; `--billing-log` appends one JSON line per closed
  session. STATUS frames (`0x80`, x and y u32 LE at bytes 5 and 9, 1 Hz, written by
  secure code) drive the intrusion flag: inside the rectangle, no session, not
  mid-handshake, not within 5 s of a close. Events: `zone_request`, `session_open`,
  `session_close` (why = left, status, superseded), `refused` (reason), `intrusion`;
  new keys `zone`, `why`, `dur_s` are added to `events.ALLOWED` by
  `zones.register_event_keys()`, so `events.py` is untouched.
- **Hooks in shared files** (kept small for the merge with master's live-sequence
  work): `responder.py` adds `--zones`, `--no-zones`, `--billing-log`, routes frames
  through the charger and STATUS payloads to it (`open_mari(on_status=...)`).
  `edhoc_frame.py` and `events.py` are not changed. `server/zones.py` links to
  `host/zones.py`; the server backend needs `zones.toml` shipped and
  `--zones <path>` in `RESPONDER_ARGS`, or it runs without a charger and zone
  requests time out on the robot (red, fail closed).
- **Tests.** `cargo test -p lake-zone --target <host triple>` (state machine and the
  baked zone); `python host/test_zones.py` (allow list, sessions, billing, refusal
  retransmission, intrusion, STATUS close, event keys, and the full hand-carried
  story); `python host/zone_sim.py` prints that story (simulated positions, real
  LAKE through the real charger). `host/zone_sim.py`'s `ZoneFsm` mirrors `lake-zone`;
  keep them in sync.

## Simulated positions (demo without Lighthouse)

- **Frame.** `[0xED, 0x13, x i32 LE, y i32 LE]`, host to robot, no session byte, mm in the
  site frame (`frame.rs` `KIND_SETPOS`, `host/simpos.py` `encode_setpos`; a test checks
  both). Compiled in always.
- **Robot.** `lake_zone::Fuse` merges the LH2 fix and the simulated position into one
  stream for `ZoneFsm::on_fix`, each sample with its own sequence: a fresh LH2 fix is
  always a sample; while the last one is younger than 2 s (`REAL_WINS_US`) the simulated
  position is ignored (logged once: `pos: sim position ignored, the LH2 fix is recent`);
  otherwise a simulated position counts as a fresh fix at every 100 ms poll (same 3-sample
  debounce), and expires 30 s (`SIM_TTL_US`) after its last frame. Coordinates are clamped
  to at least 1 mm ((0, 0) means no fix). Setpos frames are taken at any time, also during
  a handshake and from the post-handshake drain (`App::take_setpos`). Logs: `pos x= y=
  seq= (lh2)` for a new solve, `pos x= y= (sim)` when the simulated position changes, both
  at most once a second.
- **Log lines are two slotframes apart** (`LOG_SLOTS`). The network core has one log buffer;
  with one slotframe between two lines the first was lost (every `zone .. left` line before
  a `pos` line, 15 Nov 2026).
- **Backend** (`host/simpos.py`, called by `responder.py`): page command `{"cmd": "setpos",
  "target", "x", "y"}` on `.../cmd` (the lake-web login can write it). Only known robots,
  inside the field + 200 mm; at most one frame per robot per 0.4 s (a node gets about one
  downlink slot per ~265 ms slotframe, and setpos frames at 4/s cost a robot message_2 three
  times), the rest coalesced so the drop lands; nothing while that robot's zone handshake
  runs (`Charger.busy`); a held position is resent every 10 s. Each accepted command is
  published at once as `{"ev": "pos", "pos_src": "sim"}`. A STATUS position (real) from a
  robot drops its held simulated one, and setpos is refused for 3 s after one; STATUS
  positions go out as `pos` with `pos_src: "lh2"` (on a 10 mm move, or every 5 s). The held
  positions feed `Charger.on_position` once a second, as STATUS does for real ones. At start
  the backend reads the retained `.../pos/<dev>` and holds the simulated ones again.
- **Topics added**: `.../pos/<dev>` (retained, last pos / robot_pos), `.../zones` (retained,
  `Charger.state()`: field, zones, allow lists, open sessions, last 20 closed (reloaded from
  the billing log at start), intruding, refused, and each robot's last zone exit). Events
  added: `pos`, `robot_pos`, `zone_left` (from the robot's log line and from the charger
  itself, since a log line can be lost).
- **Charger changes**: `intrude_after_s` (3 s in the backend; 0, immediate, in the tests):
  a robot must stay inside unbilled and not asking that long; the clock restarts on a zone
  request and on a refusal. The backend runs `--zones` with the `zones.toml` shipped in
  `server/` and `--billing-log billing.jsonl` in its working folder
  (`/srv/apps-data/dotbot-lake/`).
- **Page** (`web/site/app.js`): Map layout from `.../zones` (arena to scale, "Charging
  station" with the entry margin dashed), robots with a SIM or LH2 tag, dragged with pointer
  events (setpos at most every 250 ms, last position always sent), a "No position" tray,
  zone badges (charging and billed kid with elapsed time, refused, intrusion), a billing
  panel, the simulated-positions banner. A robot whose LH2 position is under 5 s old cannot
  be dragged. Replay demo has a local map scenario (one demo robot not allowed).
- **Hardware check, 15 Nov 2026** (3 robots, uncalibrated): 35DDE85B43ECA461 dragged in,
  purple then green, session billed to its kid, dragged out, closed (`left`) and written to
  the billing log; 58C2998D93247C0C refused (message_3 error), intrusion 3 s later;
  4E28D141EC178D1B accepted; a Run trigger inside the zone ignored, outside OK. Once, 4E28
  went silent and came back with both cores reset ("soft-reset"), not reproduced.

## Flash and monitor

Run from this directory so `dotbot.toml` is found (`dotbot config show` prints what
is in effect). Config keys are top level in pydotbot 0.34: `conn`, `swarm_id`,
`[fw] board`, `[device] probe`. The old `[deployment.*]` format is rejected.

```sh
dotbot swarm status                        # bots must be READY (in the bootloader)
dotbot swarm flash lakers-selftest.bin -y -s   # -y no prompt, -s start after flashing
dotbot swarm monitor                       # SWARMIT_EVENT_LOG lines
dotbot swarm stop                          # back to the bootloader, before reflashing
```

Phase 2 (two terminals; the robot retries until the responder answers):

```sh
dotbot swarm flash lakers-initiator.bin -y -s
python host/responder.py -d <robot address>   # or no -d: any robot
dotbot swarm monitor                          # the robot's "hs N ... OK ... key=" lines
```

Charging zone (milestone 1) with real positions. The robots need an LH2 calibration in
the c405-arena frame and two base stations in view; without one, only simulated
positions (the page's Map layout) drive the zone logic. The server backend runs the
charger, so a local responder is only needed to debug (then stop the backend first).

```sh
dotbot swarm stop                             # robots back to the bootloader
dotbot swarm calibrate-lh2 collect --site c405-arena --tag zones   # or reuse a saved one
dotbot swarm stop                             # push refuses robots running an app
dotbot swarm calibrate-lh2 push zones --site c405-arena
dotbot swarm status                           # robots READY, LH2 calibration listed
dotbot swarm start                            # the robots already run lakers-initiator.bin
                                              # (after a zones.toml rectangle change: build, flash)
dotbot swarm monitor                          # pos ... (lh2), zone ..., hs ... lines
```

One-time provisioning, cabled, when a board is not on swarmit 0.12.0:

```sh
dotbot fw fetch
dotbot device flash mari-gateway --probe 10     # nRF5340-DK, its serial port is conn
dotbot device flash swarmit-sandbox --probe 77  # each DotBot v3
```

## Next steps

- Phase 2 works on hardware (15 Nov 2026, robot 35DDE85B43ECA461, responder on the deploy server).
- Per-device identity and Run-triggered handshakes work on hardware (15 Nov 2026, robots
  35DDE85B43ECA461 and 58C2998D93247C0C, later 4E28D141EC178D1B too).
- Robot positions on the live page.
- Charging zone milestone 1 (plan-zones steps 1 to 4, map mode included) works on
  hardware with simulated positions (15 Nov 2026). Next: Geo calibrates and carries
  robots in and out with real LH2 positions; then motion (step 5) and ELA.

## Rules

- Never flash or start anything on hardware without an explicit ask. End every change
  with the exact commands to run.
- Commit subjects `realm: imperative` (realm = crate or file). Commit locally; never
  push without an explicit ask. No AI attribution lines.
- Prose: no em dashes. No absolute local paths in committed files. Keep
  `dotbot.toml.example` generic.
