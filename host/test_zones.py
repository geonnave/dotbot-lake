#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Offline tests of the charger (host/zones.py): allow list, session open and
close, billing records and events, intrusion detection from STATUS positions,
and the whole hand-carried story through host/zone_sim.py. No radio, no broker.

    python host/test_zones.py        # or: python -m pytest host/test_zones.py
"""

from __future__ import annotations

import json
import os
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import lakers  # noqa: E402

import identity  # noqa: E402
from edhoc_frame import (  # noqa: E402
    CRED_R,
    ERR_MESSAGE_1,
    ERR_MESSAGE_3,
    KIND_ERROR,
    KIND_M1,
    KIND_M2,
    KIND_M3,
    KIND_M4,
    ResponderSessions,
    decode,
    encode,
)
from zone_sim import Clock, SimRobot, path, run, story  # noqa: E402
from zones import (  # noqa: E402
    KIND_ZONE_EXIT,
    KIND_ZONE_M1,
    Charger,
    Rect,
    load_zones,
    parse_status,
    parse_zones,
    register_event_keys,
)

ROBOT = 0x35DDE85B43ECA461  # on the allow list of the repository's zones.toml
OTHER = 0x58C2998D93247C0C  # not on it
ZONES_TOML = os.path.join(HERE, "..", "zones.toml")

TEST_ZONES = """
[zones.charger]
id = 1
rect = { x = 1100, y = 900, w = 800, h = 1000 }
margin_mm = 100
hysteresis_mm = 50
allow = ["35DDE85B43ECA461"]

[zones.dock]
id = 2
rect = { x = 0, y = 0, w = 300, h = 300 }
allow = []
"""


def status(x: int, y: int) -> bytes:
    """A swarmit STATUS payload with this position (crash report and info_gen zeroed)."""
    return bytes([0x80, 1, 1]) + (2900).to_bytes(2, "little") + x.to_bytes(4, "little") + y.to_bytes(4, "little") + bytes(31)


class Robot:
    """The robot's side of a zone handshake, in lakers-python."""

    def __init__(self, dev: int, s: int):
        self.dev, self.s = dev, s
        self.ini = lakers.EdhocInitiator()

    def zone_m1(self, zone_id: int = 1) -> bytes:
        return encode(KIND_ZONE_M1, self.s, bytes([zone_id]) + bytes(self.ini.prepare_message_1(None)))

    def m3(self, m2_frame: bytes) -> bytes:
        kind, s, m2 = decode(m2_frame)
        assert (kind, s) == (KIND_M2, self.s)
        _c_r, id_cred_r, _ead = self.ini.parse_message_2(m2)
        cred_r = lakers.credential_check_or_fetch(id_cred_r, CRED_R)
        self.ini.verify_message_2(identity.derive_private_key(self.dev), identity.ccs(self.dev), cred_r)
        m3, _ = self.ini.prepare_message_3(lakers.CredentialTransfer.ByReference)
        return encode(KIND_M3, self.s, m3)


def charger(**kw):
    events, logs = [], []
    clock = Clock()
    sessions = ResponderSessions(log=logs.append)
    ch = Charger(sessions, parse_zones(TEST_ZONES), on_event=events.append, log=logs.append, clock=clock, **kw)
    return ch, events, logs, clock


def zone_handshake(ch, dev, s, zone_id=1):
    """(m2 reply, m3 reply) of a full zone request from `dev`."""
    robot = Robot(dev, s)
    m2 = ch.handle(dev, robot.zone_m1(zone_id))
    if decode(m2)[0] != KIND_M2:
        return m2, None
    return m2, ch.handle(dev, robot.m3(m2))


def evs(events):
    return [e["ev"] for e in events]


def test_zones_toml_matches_the_firmware():
    zones = load_zones(ZONES_TOML)
    z = zones["charger"]
    # same values lake-zone bakes in (lake-zone/src/lib.rs charger_zone_is_baked_from_zones_toml)
    assert (z.id, z.rect, z.margin_mm, z.hysteresis_mm) == (1, Rect(1100, 900, 800, 1000), 100, 50)
    assert ROBOT in z.allow and OTHER not in z.allow
    assert z.entry_area == Rect(1000, 800, 1000, 1200)
    assert z.exit_area.contains(950, 750) and not z.exit_area.contains(949, 750)


def test_bad_zone_files_are_rejected():
    for bad in (
        '[zones.a]\nid = 1\nrect = {x=0,y=0,w=1,h=1}\nallow = ["35DD"]',
        "[zones.a]\nid = 300\nrect = {x=0,y=0,w=1,h=1}",
        "[zones.a]\nid = 1\nrect = {x=0,y=0,w=1,h=1}\n[zones.b]\nid = 1\nrect = {x=0,y=0,w=1,h=1}",
    ):
        try:
            parse_zones(bad)
        except ValueError:
            continue
        raise AssertionError(f"accepted: {bad}")


def test_allowed_robot_gets_a_billed_session():
    ch, events, _logs, clock = charger()
    m2, m4 = zone_handshake(ch, ROBOT, 0x10)
    assert decode(m4)[0] == KIND_M4
    assert evs(events) == ["zone_request", "session_open"]
    assert events[1] == {"dev": f"{ROBOT:016X}", "ev": "session_open", "s": "10", "zone": "charger", "kid": f"{ROBOT:016X}"}
    assert ch.open[ROBOT].kid == f"{ROBOT:016X}"
    clock.t += 42.0
    assert ch.handle(ROBOT, encode(KIND_ZONE_EXIT, 0x10, b"\x01")) is None
    close, left = events[-2:]
    assert left == {"dev": f"{ROBOT:016X}", "ev": "zone_left", "zone": "charger"}
    assert (close["ev"], close["why"], close["dur_s"], close["kid"]) == ("session_close", "left", 42.0, f"{ROBOT:016X}")
    assert ROBOT not in ch.open and len(ch.closed) == 1
    # a second exit, or one for another session, does nothing
    ch.handle(ROBOT, encode(KIND_ZONE_EXIT, 0x10, b"\x01"))
    assert len(ch.closed) == 1


def test_refused_robot_gets_no_message_4():
    ch, events, logs, _clock = charger()
    robot = Robot(OTHER, 0x22)
    m2 = ch.handle(OTHER, robot.zone_m1())
    f3 = robot.m3(m2)
    reply = ch.handle(OTHER, f3)
    assert decode(reply) == (KIND_ERROR, 0x22, bytes([ERR_MESSAGE_3]))
    assert evs(events) == ["zone_request", "refused"]
    assert events[-1]["reason"] == "not on the allow list"
    assert not ch.open
    # message_3 resent (the error frame was lost): the same refusal, no new event
    assert ch.handle(OTHER, f3) == reply
    assert evs(events) == ["zone_request", "refused"]
    assert any("not on the allow list" in m for m in logs)


def test_identity_bound_to_address_even_when_allowed():
    ch, events, _logs, _clock = charger()
    # ROBOT's (allowed) identity from OTHER's radio address: authentication fails
    robot = Robot(ROBOT, 0x30)
    m2 = ch.handle(OTHER, robot.zone_m1())
    reply = ch.handle(OTHER, robot.m3(m2))
    assert decode(reply)[0] == KIND_ERROR
    assert events[-1]["ev"] == "refused" and events[-1]["reason"] == "authentication failed"
    assert not ch.open


def test_unknown_zone_is_refused_at_message_1():
    ch, events, _logs, _clock = charger()
    m2, _ = zone_handshake(ch, ROBOT, 0x40, zone_id=9)
    assert decode(m2) == (KIND_ERROR, 0x40, bytes([ERR_MESSAGE_1]))
    assert evs(events) == ["refused"] and events[0]["reason"] == "unknown zone"


def test_empty_allow_list_refuses_everyone():
    ch, events, _logs, _clock = charger()
    _m2, reply = zone_handshake(ch, ROBOT, 0x41, zone_id=2)  # zone "dock", allow = []
    assert decode(reply)[0] == KIND_ERROR and events[-1]["zone"] == "dock"


def test_plain_handshakes_still_pass_through():
    ch, events, _logs, _clock = charger()
    robot = Robot(OTHER, 0x50)  # not on any allow list: the Run handshake is not a zone request
    m1 = encode(KIND_M1, 0x50, robot.ini.prepare_message_1(None))
    m2 = ch.handle(OTHER, m1)
    assert decode(ch.handle(OTHER, robot.m3(m2)))[0] == KIND_M4
    assert events == [] and not ch.open


def test_asking_again_supersedes_the_open_session():
    ch, events, _logs, clock = charger()
    zone_handshake(ch, ROBOT, 0x60)
    clock.t += 5
    zone_handshake(ch, ROBOT, 0x61)
    assert evs(events) == ["zone_request", "session_open", "session_close", "zone_request", "session_open"]
    assert events[2]["why"] == "superseded" and ch.open[ROBOT].s == 0x61


def test_billing_log_reloads_after_a_restart():
    with tempfile.TemporaryDirectory() as d:
        path = os.path.join(d, "billing.jsonl")
        ch, _events, _logs, clock = charger(billing_log=path)
        zone_handshake(ch, ROBOT, 0x41)
        clock.t += 7
        ch.handle(ROBOT, encode(KIND_ZONE_EXIT, 0x41, b"\x01"))
        with open(path, "a", encoding="utf-8") as f:
            f.write("not json\n")
        again, _e, _l, _c = charger(billing_log=path)
        again.load_billing()
        assert [(c["kid"], c["dur_s"], c["why"]) for c in again.state()["closed"]] == [(f"{ROBOT:016X}", 7.0, "left")]


def test_billing_log_file():
    with tempfile.TemporaryDirectory() as d:
        log = os.path.join(d, "billing.jsonl")
        ch, _events, _logs, clock = charger(billing_log=log)
        zone_handshake(ch, ROBOT, 0x70)
        clock.t += 12.5
        ch.handle(ROBOT, encode(KIND_ZONE_EXIT, 0x70, b"\x01"))
        rows = [json.loads(line) for line in open(log, encoding="utf-8")]
        assert len(rows) == 1
        assert (rows[0]["kid"], rows[0]["zone"], rows[0]["dur_s"], rows[0]["why"]) == (f"{ROBOT:016X}", "charger", 12.5, "left")


def test_parse_status():
    assert parse_status(status(1500, 1400)) == (1500, 1400)
    assert parse_status(status(0, 0)) is None  # swarmit's "no fix"
    assert parse_status(b"\xed\x01\x02") is None
    assert parse_status(status(1, 2)[:12]) is None
    try:  # cross-check with swarmit's own parser, when installed
        from dotbot_utils.protocol import Packet
        import swarmit.testbed.protocol  # noqa: F401  (registers the STATUS parser)
    except ImportError:
        return
    p = Packet.from_bytes(status(1234, 567)).payload
    assert (p.pos_x, p.pos_y) == (1234, 567)


def test_intrusion_from_status():
    ch, events, _logs, clock = charger()
    ch.on_status(OTHER, status(0, 0))  # uncalibrated: never an intruder
    ch.on_status(OTHER, status(1000, 1400))  # in the margin, not in the rectangle
    assert events == []
    ch.on_status(OTHER, status(1500, 1400))
    assert events == [{"dev": f"{OTHER:016X}", "ev": "intrusion", "zone": "charger", "x": 1500, "y": 1400}]
    ch.on_status(OTHER, status(1510, 1400))  # still inside: flagged once
    assert len(events) == 1
    ch.on_status(OTHER, status(500, 500))  # out, then in again: a new intrusion
    ch.on_status(OTHER, status(1500, 1400))
    assert evs(events) == ["intrusion", "intrusion"]
    # a robot with a session is not an intruder
    zone_handshake(ch, ROBOT, 0x11)
    ch.on_status(ROBOT, status(1500, 1400))
    assert evs(events)[-1] == "session_open"
    # right after its session closed, a lagging STATUS inside is not an intrusion either
    ch.handle(ROBOT, encode(KIND_ZONE_EXIT, 0x11, b"\x01"))
    ch.on_status(ROBOT, status(1500, 1400))
    assert evs(events)[-2:] == ["session_close", "zone_left"]
    clock.t += 10
    ch.on_status(ROBOT, status(1500, 1400))
    assert evs(events)[-1] == "intrusion"


def test_status_closes_a_session_the_robot_did_not_close():
    ch, events, _logs, clock = charger()
    zone_handshake(ch, ROBOT, 0x12)
    ch.on_status(ROBOT, status(960, 1400))  # inside the exit area: kept
    clock.t += 10
    ch.on_status(ROBOT, status(960, 1400))
    assert ROBOT in ch.open
    ch.on_status(ROBOT, status(500, 1400))  # outside: the clock starts
    clock.t += 4
    ch.on_status(ROBOT, status(500, 1400))
    assert ROBOT in ch.open
    clock.t += 1
    ch.on_status(ROBOT, status(500, 1400))
    assert ROBOT not in ch.open and events[-2]["why"] == "status" and events[-1]["ev"] == "zone_left"


def test_zone_events_pass_events_clean():
    from events import clean

    register_event_keys()
    ch, events, _logs, clock = charger()
    zone_handshake(ch, ROBOT, 0x13)
    clock.t += 3
    ch.handle(ROBOT, encode(KIND_ZONE_EXIT, 0x13, b"\x01"))
    ch.on_status(OTHER, status(1500, 1400))
    zone_handshake(ch, OTHER, 0x14)
    assert set(evs(events)) == {"zone_request", "session_open", "session_close", "zone_left", "intrusion", "refused"}
    for e in events:
        assert clean(e) == e, e


def test_hand_carried_story():
    zones = load_zones(ZONES_TOML)
    events = []
    ch, (a, b, c), _clock = story(zones, on_event=events.append)
    assert a.led == "blue" and b.led == "red"
    assert [e["ev"] for e in events if e["dev"] == f"{a.dev:016X}"] == ["zone_request", "session_open", "session_close", "zone_left"]
    assert [e["ev"] for e in events if e["dev"] == f"{b.dev:016X}"] == ["zone_request", "refused", "intrusion"]
    assert [e["ev"] for e in events if e["dev"] == f"{c.dev:016X}"] == ["intrusion"]
    assert [(s.kid, s.why) for s in ch.closed] == [(f"{a.dev:016X}", "left")]


def test_uncalibrated_robot_never_asks():
    zones = load_zones(ZONES_TOML)
    clock = Clock()
    ch = Charger(ResponderSessions(log=lambda _m: None), zones, clock=clock)
    robot = SimRobot(ROBOT, zones["charger"], ch, calibrated=False)
    run([(robot, path((300, 1400), (1500, 1400), (300, 1400)))], clock)
    assert robot.log == [] and robot.led == "blue" and not ch.open and not ch.pending


# -- simulated positions (host/simpos.py) and the page state ---------------


def test_setpos_frame_matches_the_firmware():
    from simpos import decode_setpos, encode_setpos

    f = encode_setpos(1500, -20)
    assert f.hex() == "ed13dc050000ecffffff"  # [0xED, 0x13, x i32 LE, y i32 LE], frame.rs KIND_SETPOS
    assert decode_setpos(f) == (1500, -20)
    with open(os.path.join(HERE, "..", "lakers-initiator", "src", "frame.rs"), encoding="utf-8") as src:
        assert "pub const KIND_SETPOS: u8 = 0x13;" in src.read()


def test_setpos_command_checks_and_rate():
    from simpos import SimPositions, decode_setpos

    clock = Clock()
    sp = SimPositions(clock=clock)
    known = [ROBOT]
    cmd = lambda **kw: {"cmd": "setpos", "target": f"{ROBOT:016X}", "x": 1500, "y": 1400, **kw}  # noqa: E731
    frames, events, _ = sp.command(cmd(), known)
    assert [decode_setpos(f) for _d, f in frames] == [(1500, 1400)] and frames[0][0] == ROBOT
    assert events == [{"dev": f"{ROBOT:016X}", "ev": "pos", "x": 1500, "y": 1400, "pos_src": "sim"}]
    # 50 ms later: coalesced, but the event goes out at once (the map moves)
    clock.t += 0.05
    frames, events, line = sp.command(cmd(x=1600), known)
    assert frames == [] and events[0]["x"] == 1600 and line.endswith("(coalesced)")
    assert sp.due() == []
    clock.t += sp.min_gap_s
    assert sp.due(busy=lambda d: d == ROBOT) == []  # its zone handshake runs: held back
    assert [decode_setpos(f) for _d, f in sp.due()] == [(1600, 1400)]
    assert sp.due() == []
    # refreshed every refresh_s, below the robot's 30 s TTL
    clock.t += sp.refresh_s
    assert len(sp.due()) == 1
    # rejected: unknown robot, off the field, not numbers, bad target
    assert sp.command(cmd(target="0123456789ABCDEF"), known)[0:2] == ([], [])
    assert sp.command(cmd(x=99999), known)[0:2] == ([], [])
    assert sp.command(cmd(x="1"), known)[0:2] == ([], [])
    assert sp.command(cmd(x=True), known)[0:2] == ([], [])
    assert sp.command(cmd(target="35DD"), known)[0:2] == ([], [])
    assert sp.positions() == {ROBOT: (1600, 1400)}


def test_real_position_wins_over_setpos():
    from simpos import SimPositions

    clock = Clock()
    sp = SimPositions(clock=clock)
    sp.command({"cmd": "setpos", "target": f"{ROBOT:016X}", "x": 1500, "y": 1400}, [ROBOT])
    assert sp.on_real(ROBOT) is True  # the held sim position is dropped
    assert sp.positions() == {} and sp.due() == []
    frames, events, line = sp.command({"cmd": "setpos", "target": f"{ROBOT:016X}", "x": 10, "y": 10}, [ROBOT])
    assert (frames, events) == ([], []) and "LH2" in line
    clock.t += sp.real_wins_s
    frames, _events, _line = sp.command({"cmd": "setpos", "target": f"{ROBOT:016X}", "x": 10, "y": 10}, [ROBOT])
    assert len(frames) == 1


def test_intrusion_waits_for_the_robot_to_ask():
    ch, events, _logs, clock = charger(intrude_after_s=3.0)
    ch.on_position(OTHER, 1500, 1400)  # dropped on the map: not an intruder yet
    clock.t += 1
    zone_handshake(ch, OTHER, 0x21)  # it asks and is refused
    assert evs(events) == ["zone_request", "refused"]
    assert ch.state()["refused"] == [{"dev": f"{OTHER:016X}", "zone": "charger", "t": int(clock.t * 1000)}]
    ch.on_position(OTHER, 1500, 1400)
    clock.t += 2
    ch.on_position(OTHER, 1500, 1400)
    assert evs(events) == ["zone_request", "refused"]
    clock.t += 1
    ch.on_position(OTHER, 1500, 1400)  # 3 s inside after the refusal: flagged
    assert evs(events)[-1] == "intrusion"
    assert ch.state()["intruding"] == [{"dev": f"{OTHER:016X}", "zone": "charger"}]
    ch.on_position(OTHER, 300, 300)  # carried out: both flags clear, and the host says it left
    assert events[-1] == {"dev": f"{OTHER:016X}", "ev": "zone_left", "zone": "charger"}
    st = ch.state()
    assert st["intruding"] == [] and st["refused"] == []


def test_state_for_the_page():
    ch, _events, _logs, clock = charger(field_rect={"x": 0, "y": 0, "w": 2000, "h": 2000})
    v0 = ch.version
    zone_handshake(ch, ROBOT, 0x31)
    st = ch.state()
    assert ch.version > v0
    assert st["field"] == {"x": 0, "y": 0, "w": 2000, "h": 2000}
    assert st["zones"][0] == {
        "name": "charger", "id": 1, "rect": {"x": 1100, "y": 900, "w": 800, "h": 1000},
        "margin_mm": 100, "hysteresis_mm": 50, "allow": [f"{ROBOT:016X}"],
    }
    assert [(o["dev"], o["kid"], o["s"]) for o in st["open"]] == [(f"{ROBOT:016X}", f"{ROBOT:016X}", "31")]
    clock.t += 12.5
    ch.handle(ROBOT, encode(KIND_ZONE_EXIT, 0x31, b"\x01"))
    st = ch.state()
    assert st["open"] == [] and st["closed"][0]["dur_s"] == 12.5 and st["closed"][0]["why"] == "left"
    json.dumps(st)


def test_repository_zones_toml():
    from zones import parse_field

    with open(ZONES_TOML, encoding="utf-8") as f:
        text = f.read()
    assert parse_field(text) == {"x": 0, "y": 0, "w": 2000, "h": 2000}
    allow = parse_zones(text)["charger"].allow
    assert ROBOT in allow and 0x4E28D141EC178D1B in allow and OTHER not in allow


def test_robot_pos_lines_and_events():
    from events import clean, parse_robot_log

    register_event_keys()
    assert parse_robot_log(ROBOT, "pos x=1500 y=1400 (sim)") == {
        "dev": f"{ROBOT:016X}", "ev": "robot_pos", "x": 1500, "y": 1400, "pos_src": "sim"}
    assert parse_robot_log(ROBOT, "pos x=12 y=34 seq=56 (lh2)")["pos_src"] == "lh2"
    assert parse_robot_log(ROBOT, "pos x=12 y=34 seq=56") is None  # images before the sim mode
    assert parse_robot_log(ROBOT, "zone charger: left at (300, 1400)") == {
        "dev": f"{ROBOT:016X}", "ev": "zone_left", "zone": "charger"}
    e = {"dev": f"{ROBOT:016X}", "ev": "pos", "x": 1, "y": 2, "pos_src": "sim"}
    assert clean(e) == e
    assert "pos_src" not in clean({**e, "pos_src": "gps"})


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"{len(tests)} tests passed")
