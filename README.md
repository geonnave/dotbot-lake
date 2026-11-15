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

This is a clean restart of the IETF 126 hackathon work in
[lakers-dotbot](https://github.com/geonnave/lakers-dotbot), on current lakers and
swarmit 0.12.0.

## Layout

| Path | What it is |
|---|---|
| `lakers-selftest/` | The sandbox app: initiator + responder loopback. |
| `swarmit-nsc/` | Rust bindings to the swarmit non-secure-callable (NSC) veneers, plus the vendored import library `cmse_veneers.o` (swarmit 0.12.0). |
| `lakers/` | Git submodule, lake-rs/lakers pinned to `cac9ef7`. |
| `scripts/build.sh` | Build + objcopy to `lakers-selftest.bin`. |
| `scripts/verify-veneers.sh` | Check `cmse_veneers.o` against a swarmit bootloader release. |
| `dotbot.toml.example` | Swarm config template (copy to `dotbot.toml`). |

## Build

```sh
git clone --recurse-submodules <this-repo>    # or: git submodule update --init
rustup target add thumbv8m.main-none-eabihf   # toolchain 1.96.1 is pinned in rust-toolchain.toml
rustup component add llvm-tools
cargo install cargo-binutils                  # provides rust-objcopy
./scripts/build.sh                            # -> lakers-selftest.bin
```

No SEGGER Embedded Studio and no arm-none-eabi-gcc are needed.

## Run on the robots

Needs a DotBot v3 running the swarmit 0.12.0 sandbox host firmware, an nRF5340-DK
running the mari gateway firmware, and the `dotbot` CLI from
[PyDotBot](https://pypi.org/project/pydotbot/) 0.34.

```sh
python3 -m venv .venv && .venv/bin/pip install pydotbot   # brings swarmit 0.12.0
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

## Next steps

1. Phase 2: an end-to-end handshake between a robot and a computer, with
   [lakers-python](https://pypi.org/project/lakers-python/) on the host side and the
   EDHOC messages carried over the swarm data channel.
2. A demo built on that.

## Credits

- [lakers](https://github.com/lake-rs/lakers) (BSD-3-Clause, Inria), as a git submodule.
- `swarmit-nsc/cmse_veneers.o` is `sample/cmse_implib.a` from
  [DotBots/swarmit](https://github.com/DotBots/swarmit) 0.12.0 (BSD-3-Clause, Inria).

## License

BSD-3-Clause. See [LICENSE](LICENSE).
