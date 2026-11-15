# SPDX-License-Identifier: BSD-3-Clause
"""Simulated robot positions for the charging-zone demo without Lighthouse.

The live page's map mode lets anyone drag a robot; each drag publishes

    {"cmd": "setpos", "target": "<16 hex digits>", "x": <mm>, "y": <mm>}

on dotbot-lake/<swarm>/cmd. `SimPositions` turns that into a setpos frame for
the robot, `[0xED, 0x13, x i32 LE, y i32 LE]` (lakers-initiator `frame.rs`), and a
`pos` event with `pos_src: "sim"`, so the map moves at once. The robot treats the
position like an LH2 fix with its own sequence (`lake_zone::Fuse`): same zone
state machine, same debounce; a real fix younger than 2 s wins, and a simulated
position expires on the robot 30 s after its last frame.

Host side:

- Only robots the host knows of, and positions inside the field grown by
  `slack_mm`. At most one frame per robot per `min_gap_s` (0.4 s: the downlink
  has about one slot per robot per ~265 ms slotframe, and the handshake needs
  some): a faster command is not dropped but coalesced, the latest one goes out
  when its turn comes (`due()`), so a drop at the end of a fast drag always
  lands. While the robot's zone handshake runs (`busy`), nothing is sent to it.
- A held position is sent again every `refresh_s` (below the robot's 30 s TTL),
  so the robot keeps it while the page shows it.
- Real wins here too: a robot whose secure-side STATUS position (LH2) is younger
  than `real_wins_s` gets no setpos, and its held simulated position is dropped.
- `positions()`: the held simulated positions, for the charger's intrusion check
  and its backup session close (host/zones.py `on_position`).
"""

from __future__ import annotations

import struct
import time
from dataclasses import dataclass, field
from typing import Callable

from edhoc_frame import MAGIC

KIND_SETPOS = 0x13


def encode_setpos(x: int, y: int) -> bytes:
    return bytes([MAGIC, KIND_SETPOS]) + struct.pack("<ii", x, y)


def decode_setpos(frame: bytes) -> tuple[int, int] | None:
    if len(frame) < 10 or frame[0] != MAGIC or frame[1] != KIND_SETPOS:
        return None
    return struct.unpack("<ii", frame[2:10])


@dataclass
class Held:
    x: int
    y: int
    sent: tuple[int, int] | None = None  # last position sent to the robot
    sent_at: float = float("-inf")
    dirty: bool = True  # (x, y) not sent yet


@dataclass
class SimPositions:
    field_rect: tuple[int, int, int, int] = (0, 0, 2000, 2000)  # x, y, w, h (zones.toml `field`)
    slack_mm: int = 200
    # One frame per robot per 0.4 s: a node gets about one downlink slot per slotframe (~265 ms), and
    # setpos frames must leave room for the zone handshake's message_2 and message_4.
    min_gap_s: float = 0.4
    refresh_s: float = 10.0  # resend a held position (the robot's TTL is 30 s)
    real_wins_s: float = 3.0  # STATUS is 1 Hz: a real position this recent shadows the sim
    max_per_s: int = 40  # all robots together
    clock: Callable[[], float] = time.monotonic
    held: dict = field(default_factory=dict)  # robot address -> Held
    real_at: dict = field(default_factory=dict)  # robot address -> clock() of the last STATUS position
    recent: list = field(default_factory=list)  # clock() of accepted commands, last second

    def real_recent(self, dev: int, now: float | None = None) -> bool:
        now = self.clock() if now is None else now
        return now - self.real_at.get(dev, float("-inf")) < self.real_wins_s

    def command(self, cmd: dict, known, busy=lambda _dev: False) -> tuple[list[tuple[int, bytes]], list[dict], str]:
        """(frames as (destination, frame), events, log line) for one setpos command."""
        if not isinstance(cmd, dict) or cmd.get("cmd") != "setpos":
            return [], [], f"cmd: ignored {str(cmd)[:60]}"
        target = str(cmd.get("target", ""))
        try:
            dev = int(target, 16)
        except ValueError:
            return [], [], f"setpos: bad target {target[:20]!r}"
        if len(target) != 16:
            return [], [], f"setpos: bad target {target[:20]!r}"
        x, y = cmd.get("x"), cmd.get("y")
        if not all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in (x, y)):
            return [], [], "setpos: x and y must be numbers (mm)"
        x, y = int(round(x)), int(round(y))
        fx, fy, fw, fh = self.field_rect
        s = self.slack_mm
        if not (fx - s <= x <= fx + fw + s and fy - s <= y <= fy + fh + s):
            return [], [], f"setpos: {dev:016X} ({x}, {y}) is off the field"
        if dev not in set(known):
            return [], [], f"setpos: {dev:016X} is not a known robot"
        now = self.clock()
        if self.real_recent(dev, now):
            self.held.pop(dev, None)
            return [], [], f"setpos: {dev:016X} ignored, it has a recent LH2 position"
        self.recent = [t for t in self.recent if now - t < 1.0]
        if len(self.recent) >= self.max_per_s:
            return [], [], "setpos: rate limited (all robots)"
        self.recent.append(now)
        h = self.held.get(dev)
        if h is None:
            h = self.held[dev] = Held(x, y)
        else:
            h.x, h.y, h.dirty = x, y, True
        event = {"dev": f"{dev:016X}", "ev": "pos", "x": x, "y": y, "pos_src": "sim"}
        frames = [] if busy(dev) else self._flush(dev, h, now)
        line = f"setpos: {dev:016X} ({x}, {y})" + ("" if frames else " (coalesced)")
        return frames, [event], line

    def _flush(self, dev: int, h: Held, now: float) -> list[tuple[int, bytes]]:
        if now - h.sent_at < self.min_gap_s:
            return []
        h.sent, h.sent_at, h.dirty = (h.x, h.y), now, False
        return [(dev, encode_setpos(h.x, h.y))]

    def due(self, busy=lambda _dev: False) -> list[tuple[int, bytes]]:
        """Frames to send now: coalesced updates whose turn came, and refreshes."""
        now = self.clock()
        out = []
        for dev, h in list(self.held.items()):
            if self.real_recent(dev, now) or busy(dev):
                continue
            if h.dirty or now - h.sent_at >= self.refresh_s:
                h.dirty = True
                out += self._flush(dev, h, now)
        return out

    def adopt(self, dev: int, x: int, y: int) -> None:
        """A simulated position found retained on the broker at start: hold it again."""
        if dev not in self.held:
            self.held[dev] = Held(int(x), int(y))

    def on_real(self, dev: int) -> bool:
        """A real (STATUS, LH2) position from `dev`; True if it dropped a held sim position."""
        self.real_at[dev] = self.clock()
        return self.held.pop(dev, None) is not None

    def positions(self) -> dict[int, tuple[int, int]]:
        """Held simulated positions, robots with a recent real one left out."""
        now = self.clock()
        return {d: (h.x, h.y) for d, h in self.held.items() if not self.real_recent(d, now)}
