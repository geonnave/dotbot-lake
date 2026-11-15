#!/bin/sh
# Build the sandbox OTA payload and emit a raw .bin for `dotbot swarm flash`.
#
# Built with `-p` on purpose: a workspace-wide build can unify features with
# other crates (e.g. enable cortex-m-rt/device, which then demands a PAC
# interrupt table this no-PAC sandbox app does not have).
set -e
cd "$(dirname "$0")/.."
CRATE=${1:-lakers-selftest}
cargo build -p "$CRATE" --release
rust-objcopy -O binary "target/thumbv8m.main-none-eabihf/release/$CRATE" "$CRATE.bin"
echo "built $CRATE.bin ($(wc -c < "$CRATE.bin" | tr -d ' ') bytes)"
