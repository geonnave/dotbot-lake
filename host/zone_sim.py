#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Offline charging-zone run: simulated positions, real LAKE, real charger.

No radio, no Lighthouse. Each simulated robot is carried along a path at 10 fixes
per second; a Python mirror of the robot's zone state machine (lake-zone, same
rules: 3 fresh fixes in a row, entry at rect + margin, exit at rect + margin +
hysteresis) decides when to ask. Its LAKE handshake is a lakers-python
Initiator with the robot's per-device identity and framing, answered by the
same ResponderSessions + Charger that host/responder.py runs. Once a second each
robot also sends the swarmit STATUS position the charger uses for intrusions.

    python host/zone_sim.py                 # the default story, zones.toml of the repository
    python host/zone_sim.py --zones my.toml

The default story: an allowed robot is carried into the charging zone and out
again (green, session billed, closed); a robot off the allow list is carried in
(red, refused, then flagged as an intruder once inside); a robot with no app
running is put inside (intrusion from STATUS alone).
"""

from __future__ import annotations

import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import lakers  # noqa: E402

import identity  # noqa: E402
from edhoc_frame import CRED_R, KIND_M2, KIND_M3, KIND_M4, ResponderSessions, decode, encode  # noqa: E402
from zones import KIND_ZONE_EXIT, KIND_ZONE_M1, Charger, Zone, load_zones  # noqa: E402

DEBOUNCE = 3  # lake-zone DEBOUNCE

NO_FIX, FREE, REQUESTING, AUTHORIZED, REFUSED = "NO_FIX", "FREE", "REQUESTING", "AUTHORIZED", "REFUSED"


class ZoneFsm:
    """Python mirror of lake-zone's ZoneFsm (lake-zone/src/lib.rs)."""

    def __init__(self, zone: Zone):
        self.zone = zone
        self.state = NO_FIX
        self.last_seq = 0
        self.count = 0

    def on_fix(self, seq: int, x: int, y: int) -> str | None:
        if seq == 0 or seq == self.last_seq or (x == 0 and y == 0):
            return None
        self.last_seq = seq
        if self.state == NO_FIX:
            self.state, self.count = FREE, 0
            return self._free(x, y) or "first_fix"
        if self.state == FREE:
            return self._free(x, y)
        if self.state in (AUTHORIZED, REFUSED):
            if self.zone.exit_area.contains(x, y):
                self.count = 0
                return None
            self.count += 1
            if self.count < DEBOUNCE:
                return None
            was_open = self.state == AUTHORIZED
            self.state, self.count = FREE, 0
            return "left_open" if was_open else "left"
        return None

    def _free(self, x: int, y: int) -> str | None:
        if not self.zone.entry_area.contains(x, y):
            self.count = 0
            return None
        self.count += 1
        if self.count < DEBOUNCE:
            return None
        self.state, self.count = REQUESTING, 0
        return "request"

    def on_result(self, accepted: bool) -> str | None:
        if self.state != REQUESTING:
            return None
        self.count = 0
        self.state = AUTHORIZED if accepted else REFUSED
        return "opened" if accepted else "refused"


class SimRobot:
    """One robot: zone state machine + lakers-python Initiator, talking to `charger`."""

    LED = {NO_FIX: "blue", FREE: "blue", REQUESTING: "purple", AUTHORIZED: "green", REFUSED: "red"}

    def __init__(self, device_id: int, zone: Zone, charger: Charger, calibrated: bool = True, session: int = 0x40):
        self.dev = device_id
        self.fsm = ZoneFsm(zone)
        self.charger = charger
        self.calibrated = calibrated
        self.session = session
        self.zone_session: int | None = None
        self.seq = 0
        self.x = self.y = 0
        self.log: list[str] = []

    @property
    def led(self) -> str:
        return self.LED[self.fsm.state]

    def _say(self, line: str) -> None:
        self.log.append(line)

    def handshake(self) -> bool:
        """A zone request, the robot's side; True when message_4 came back."""
        self.session = (self.session + 1) & 0xFF
        s = self.session
        ini = lakers.EdhocInitiator()
        m1 = ini.prepare_message_1(None)
        reply = self.charger.handle(self.dev, encode(KIND_ZONE_M1, s, bytes([self.fsm.zone.id]) + bytes(m1)))
        if reply is None or decode(reply)[0] != KIND_M2:
            return False
        _c_r, id_cred_r, _ead_2 = ini.parse_message_2(decode(reply)[2])
        cred_r = lakers.credential_check_or_fetch(id_cred_r, CRED_R)
        ini.verify_message_2(identity.derive_private_key(self.dev), identity.ccs(self.dev), cred_r)
        m3, _prk_out = ini.prepare_message_3(lakers.CredentialTransfer.ByReference)
        reply = self.charger.handle(self.dev, encode(KIND_M3, s, m3))
        if reply is None or decode(reply)[0] != KIND_M4:
            return False
        ini.process_message_4(decode(reply)[2])
        return True

    def carry_to(self, x: int, y: int) -> None:
        """One step of the hand-carried path: a fresh LH2 fix at (x, y)."""
        self.x, self.y = x, y
        if not self.calibrated:
            return  # sequence stays 0: no fix, no zone logic
        self.seq += 1
        e = self.fsm.on_fix(self.seq, x, y)
        name = self.fsm.zone.name
        if e == "first_fix":
            self._say(f"zone {name}: first fix at ({x}, {y}), logic on")
        elif e == "request":
            self._say(f"zone {name}: request at ({x}, {y})")
            ok = self.handshake()
            r = self.fsm.on_result(ok)
            if r == "opened":
                self.zone_session = self.session
                self._say(f"zone {name}: session open s={self.session:02X}")
            else:
                self._say(f"zone {name}: refused s={self.session:02X}")
        elif e == "left_open":
            s, self.zone_session = self.zone_session, None
            self.charger.handle(self.dev, encode(KIND_ZONE_EXIT, s, bytes([self.fsm.zone.id])))
            self._say(f"zone {name}: left at ({x}, {y}), session closed s={s:02X}")
        elif e == "left":
            self._say(f"zone {name}: left at ({x}, {y})")

    def status(self) -> bytes:
        """The swarmit STATUS payload the network core sends (secure-side position)."""
        x, y = (self.x, self.y) if self.calibrated else (0, 0)
        return bytes([0x80, 1, 1]) + (2900).to_bytes(2, "little") + x.to_bytes(4, "little") + y.to_bytes(4, "little")


def path(*points: tuple[int, int], step_mm: int = 40) -> list[tuple[int, int]]:
    """Points every `step_mm` along straight segments (a hand carry, ~0.4 m/s at 10 Hz)."""
    out = [points[0]]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        n = max(1, int(max(abs(x1 - x0), abs(y1 - y0)) / step_mm))
        out += [(round(x0 + (x1 - x0) * i / n), round(y0 + (y1 - y0) * i / n)) for i in range(1, n + 1)]
    return out


class Clock:
    def __init__(self, t: float = 1_800_000_000.0):
        self.t = t

    def __call__(self) -> float:
        return self.t


def run(robots_paths: list[tuple[SimRobot, list[tuple[int, int]]]], clock: Clock, dt: float = 0.1) -> None:
    """Advance every robot along its path at 10 Hz; STATUS once a second."""
    longest = max(len(p) for _r, p in robots_paths)
    for i in range(longest):
        for robot, p in robots_paths:
            robot.carry_to(*p[min(i, len(p) - 1)])
        if i % round(1 / dt) == 0:
            for robot, _p in robots_paths:
                robot.charger.on_status(robot.dev, robot.status())
        clock.t += dt


def story(zones: dict[str, Zone], on_event=None, log=lambda _m: None, billing_log=None):
    """The default scenario. Returns (charger, robots, clock)."""
    zone = zones["charger"]
    clock = Clock()
    sessions = ResponderSessions(log=log)
    charger = Charger(sessions, zones, on_event=on_event, log=log, clock=clock, billing_log=billing_log)
    allowed = sorted(zone.allow)[0] if zone.allow else 0x35DDE85B43ECA461
    other = 0x58C2998D93247C0C if allowed != 0x58C2998D93247C0C else 0x0123456789ABCDEF
    a = SimRobot(allowed, zone, charger)
    b = SimRobot(other, zone, charger, session=0x80)
    c = SimRobot(0x0000000000000C0C, zone, charger, calibrated=True)  # no app: STATUS only
    r, cy = zone.rect, zone.rect.y + zone.rect.h // 2
    inside = (r.x + r.w // 2, cy)
    a_path = path((300, cy), inside, inside, (300, cy))
    b_path = path((300, cy - 300), (r.x + 200, cy - 300), (r.x + 200, cy - 300))
    c_path = [(r.x + r.w - 100, r.y + 100)] * 30
    run([(a, a_path), (b, b_path)], clock)
    # robot c: never runs the app, only its STATUS frames reach the charger
    for i in range(3):
        c.x, c.y = c_path[0]
        charger.on_status(c.dev, c.status())
        clock.t += 1.0
    return charger, (a, b, c), clock


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    here = os.path.dirname(os.path.abspath(__file__))
    parser.add_argument("--zones", default=os.path.join(here, "..", "zones.toml"))
    args = parser.parse_args()
    zones = load_zones(args.zones)
    events = []
    charger, robots, _clock = story(zones, on_event=events.append, log=lambda m: print(f"  host  {m}"))
    print()
    for e in events:
        rest = " ".join(f"{k}={v}" for k, v in e.items() if k not in ("ev", "dev"))
        print(f"  event {e['ev']:<14} {e['dev']} {rest}")
    print()
    for r in robots:
        print(f"  robot {r.dev:016X} LED {r.led}")
        for line in r.log:
            print(f"        {line}")
    print()
    for sess in charger.closed:
        print(f"  billed {sess.kid} {sess.dur_s} s in {sess.zone} ({sess.why})")


if __name__ == "__main__":
    main()
