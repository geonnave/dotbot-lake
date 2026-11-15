# dotbot-lake - agent guide

Runs [lakers](https://github.com/lake-rs/lakers) (Rust EDHOC, RFC 9528) on a DotBot
(nRF5340 app core) inside the swarmit TrustZone sandbox, deployed over the air.
`README.md` is the human overview; this file holds the details that are easy to get
wrong.

## Layout

```
dotbot-lake/
├── lakers-selftest/     sandbox app: EDHOC initiator + responder loopback in one image
├── swarmit-nsc/         extern "C" bindings + vendored NSC import library (cmse_veneers.o)
├── lakers/              git submodule, lake-rs/lakers pinned to cac9ef7 (main, 2026-11-13)
├── scripts/build.sh     cargo build -p <crate> --release + rust-objcopy -> <crate>.bin
├── scripts/verify-veneers.sh   compare cmse_veneers.o with a swarmit release map
├── dotbot.toml.example  swarm config template (dotbot.toml is gitignored)
└── .venv/               pydotbot from PyPI (gitignored)
```

## Toolchain

- `rust-toolchain.toml` pins stable **1.96.1**, the same release lakers pins, with
  target `thumbv8m.main-none-eabihf` and `llvm-tools`. No nightly is needed.
- `rust-objcopy` comes from `cargo install cargo-binutils`; `arm-none-eabi-objcopy`
  is an equivalent fallback.
- Host Python: `.venv` with `pip install pydotbot` (0.34.0). It pulls `swarmit`
  0.12.0, which provides the `dotbot swarm ...` commands. pydotbot flashes the swarmit
  firmware release whose tag equals the installed `swarmit` package version.

## Build

```sh
./scripts/build.sh                      # -> lakers-selftest.bin (about 48 KB)
```

- Always build with **`-p <crate>`** (the script does). A workspace-wide build can
  unify features and enable `cortex-m-rt/device`, which then demands a PAC interrupt
  table this no-PAC app does not have.
- Each app crate's `build.rs` copies `memory.x`, writes an **empty `device.x`** (so
  cortex-m-rt's `INCLUDE device.x` resolves; device IRQs fall through to
  DefaultHandler) and passes `-Tlink.x`. Linker args live per crate, not in
  `.cargo/config.toml`.

## Sandbox memory map and ABI (swarmit 0.12.0)

- **Image**: a bare Cortex-M image at flash `0x10000`, no header. The bootloader reads
  word 0 as MSP and word 1 as the reset vector, sets `VTOR_NS` and jumps. Check with
  `xxd -l 8 lakers-selftest.bin`: MSP `0x20040000`, reset vector in `0x1xxxx` with
  the Thumb bit set.
- **RAM**: `0x20020000`, 128 KiB (the swarmit sample's `RAM1`). Secure RAM is the
  first 32 KiB.
- **NSC veneers**: 16 entry points at `0xFF00-0xFF78` (8 bytes apart, `SG` + branch).
  They are declared in swarmit `device/bootloader/Source/cmse_implib.h`.
  `swarmit-nsc` binds the 11 with scalar or byte-buffer arguments; the 5 LH2
  localization veneers take C structs and are not bound yet.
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

One-time provisioning, cabled, when a board is not on swarmit 0.12.0:

```sh
dotbot fw fetch
dotbot device flash mari-gateway --probe 10     # nRF5340-DK, its serial port is conn
dotbot device flash swarmit-sandbox --probe 77  # each DotBot v3
```

## Next steps

- Phase 2: end-to-end handshake between a robot and a computer. The robot runs one
  EDHOC role, the host runs the other with lakers-python, and the messages travel
  over `swarmit_send_data_packet` (max 253 bytes) and the IPC downlink callback.
  Pace uplinks with `swarmit_get_min_tx_interval_us`.
- Then a demo.

## Rules

- Never flash or start anything on hardware without an explicit ask. End every change
  with the exact commands to run.
- Commit subjects `realm: imperative` (realm = crate or file). Commit locally; never
  push without an explicit ask. No AI attribution lines.
- Prose: no em dashes. No absolute local paths in committed files. Keep
  `dotbot.toml.example` generic.
