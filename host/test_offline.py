#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Offline test: the host responder against a lakers-python Initiator.

No radio, no broker. A lakers-python Initiator plays the robot, with the
robot's credentials and framing, and feeds its frames to the same
ResponderSessions that host/responder.py uses. Proves the framing, the
retransmission handling, that CRED_I / CRED_R match on both sides, and the
per-device identity (host/identity.py): derivation, kid = device id, and the
binding of the kid to the radio source address.

    python host/test_offline.py        # or: python -m pytest host/test_offline.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import lakers  # noqa: E402

import identity  # noqa: E402
from edhoc_frame import (  # noqa: E402
    BROADCAST,
    KIND_TRIGGER,
    Triggers,
    CRED_I,
    CRED_R,
    ERR_MESSAGE_3,
    HEADER_LEN,
    I,
    KIND_ERROR,
    KIND_M1,
    KIND_M2,
    KIND_M3,
    KIND_M4,
    MAX_FRAME,
    ResponderSessions,
    decode,
    encode,
    key_id,
)

ROBOT = 0x35DDE85B43ECA461
OTHER = 0x0123456789ABCDEF

# Known answers shared with device-identity/src/lib.rs (the Rust derivation the
# robot runs): public key x for three device ids.
VECTORS = {
    0x35DDE85B43ECA461: "54f0604401fb5f267f7dfdc1d88d4ac6f24aea8af7928357eb364e199c35eb9a",
    0x0000000000000001: "92917d1a01c863865bdc703e45f0f6f0ccf3876b48ddf9b4ddcc720eefc4e303",
    0xFFFFFFFFFFFFFFFF: "24852f686d8c51d2b2aabae751601a2295cf021922ae01147587ecd4d0985ca5",
}
CCS_35DD = (
    "a202703335444445383542343345434134363108a101a50102024835dde85b43eca461200121582054f0"
    "604401fb5f267f7dfdc1d88d4ac6f24aea8af7928357eb364e199c35eb9a22582013a3f46c40f44a08e6"
    "3897d1e16611a782297fda3ab2a0f01fbdf88259e1e878"
)


class Robot:
    """The robot's side of lakers-initiator, in lakers-python."""

    def __init__(self, session: int, device_id: int = ROBOT, cred_i: bytes | None = None, i: bytes | None = None):
        self.session = session
        self.cred_i = identity.ccs(device_id) if cred_i is None else cred_i
        self.i = identity.derive_private_key(device_id) if i is None else i
        self.initiator = lakers.EdhocInitiator()

    def message_1(self) -> bytes:
        return encode(KIND_M1, self.session, self.initiator.prepare_message_1(None))

    def message_3(self, frame: bytes) -> bytes:
        kind, session, m2 = decode(frame)
        assert (kind, session) == (KIND_M2, self.session)
        _c_r, id_cred_r, _ead_2 = self.initiator.parse_message_2(m2)
        valid_cred_r = lakers.credential_check_or_fetch(id_cred_r, CRED_R)
        self.initiator.verify_message_2(self.i, self.cred_i, valid_cred_r)
        m3, self.prk_out = self.initiator.prepare_message_3(lakers.CredentialTransfer.ByReference)
        return encode(KIND_M3, self.session, m3)

    def finish(self, frame: bytes) -> str:
        kind, session, m4 = decode(frame)
        assert (kind, session) == (KIND_M4, self.session)
        self.initiator.process_message_4(m4)
        secret = self.initiator.edhoc_exporter(0, [], 16)
        salt = self.initiator.edhoc_exporter(1, [], 8)
        return key_id(secret, salt)


def _host(**kwargs):
    results, logs = [], []
    return ResponderSessions(log=logs.append, on_result=results.append, **kwargs), results, logs


def _run(host, src, robot):
    """Full handshake from radio address `src`; (robot key_id or None, last reply)."""
    m2 = host.handle(src, robot.message_1())
    reply = host.handle(src, robot.message_3(m2))
    if decode(reply)[0] != KIND_M4:
        return None, reply
    return robot.finish(reply), reply


def test_handshake():
    host, results, _ = _host()
    robot = Robot(session=0x42)
    m2 = host.handle(ROBOT, robot.message_1())
    m4 = host.handle(ROBOT, robot.message_3(m2))
    robot_key = robot.finish(m4)
    assert len(results) == 1
    r = results[0]
    assert r.src == ROBOT and r.session == 0x42
    assert r.key_id == robot_key
    assert r.prk_out == bytes(robot.prk_out)
    assert max(r.sizes) + HEADER_LEN <= MAX_FRAME
    # message_3: 8 more kid bytes than the 1-byte test kid, and the ciphertext
    # (26 B) now needs a 2-byte bstr header: 19 + 8 + 1.
    assert r.sizes[2] == 28
    print(f"handshake OK: sizes={r.sizes} key={r.key_id}")


def test_retransmissions_get_the_cached_reply():
    host, results, _ = _host()
    robot = Robot(session=7)
    f1 = robot.message_1()
    m2 = host.handle(ROBOT, f1)
    assert host.handle(ROBOT, f1) == m2  # message_2 lost, robot resends message_1
    f3 = robot.message_3(m2)
    m4 = host.handle(ROBOT, f3)
    assert host.handle(ROBOT, f3) == m4  # message_4 lost, robot resends message_3
    assert robot.finish(m4) == results[0].key_id
    assert len(results) == 1


def test_new_session_replaces_old():
    host, results, _ = _host()
    old = Robot(session=1)
    host.handle(ROBOT, old.message_1())
    robot = Robot(session=2)
    m2 = host.handle(ROBOT, robot.message_1())
    assert (ROBOT, 1) not in host.sessions
    # A late message_3 of the abandoned session is ignored.
    assert host.handle(ROBOT, encode(KIND_M3, 1, b"\x00" * 19)) is None
    assert robot.finish(host.handle(ROBOT, robot.message_3(m2))) == results[0].key_id


def test_wrong_initiator_credential_is_rejected():
    host, results, _ = _host()
    # A robot with a different static key under the same kid fails message_3.
    other_i, _pub = lakers.p256_generate_key_pair()
    robot = Robot(session=9, i=bytes(other_i))
    m2 = host.handle(ROBOT, robot.message_1())
    reply = host.handle(ROBOT, robot.message_3(m2))
    assert decode(reply) == (KIND_ERROR, 9, bytes([ERR_MESSAGE_3]))
    assert not results


def test_derivation_is_deterministic_and_matches_rust():
    for device_id, x in VECTORS.items():
        assert identity.public_key(device_id)[0].hex() == x
        assert identity.derive_private_key(device_id) == identity.derive_private_key(device_id)
    assert identity.ccs(ROBOT).hex() == CCS_35DD
    cred = lakers.Credential(identity.ccs(ROBOT))
    assert bytes(cred.kid()) == ROBOT.to_bytes(8, "big")
    assert identity.public_key(ROBOT) != identity.public_key(OTHER)


def test_two_devices_get_different_keys():
    host, results, _ = _host()
    key_a, _ = _run(host, ROBOT, Robot(session=3, device_id=ROBOT))
    key_b, _ = _run(host, OTHER, Robot(session=3, device_id=OTHER))
    assert key_a and key_b and key_a != key_b
    assert [r.src for r in results] == [ROBOT, OTHER]
    assert results[0].key_id == key_a and results[1].key_id == key_b


def test_identity_must_match_source_address():
    events = []
    host, results, logs = _host(on_event=events.append)
    # OTHER's (valid) identity, sent from ROBOT's radio address.
    key, reply = _run(host, ROBOT, Robot(session=5, device_id=OTHER))
    assert key is None and decode(reply) == (KIND_ERROR, 5, bytes([ERR_MESSAGE_3]))
    assert not results
    assert any("does not match source address" in m for m in logs)
    fail = events[-1]
    assert (fail["ev"], fail["kid"], fail["bind"]) == ("fail", f"{OTHER:016X}", "mismatch")
    # The same handshake passes with the binding turned off.
    host, results, _ = _host(bind=False)
    key, _ = _run(host, ROBOT, Robot(session=5, device_id=OTHER))
    assert key == results[0].key_id and results[0].identity["bind"] == "off"


def test_legacy_credential_only_with_flag():
    robot = lambda: Robot(session=6, cred_i=CRED_I, i=I)  # noqa: E731
    host, results, _ = _host()
    key, reply = _run(host, ROBOT, robot())
    assert key is None and decode(reply) == (KIND_ERROR, 6, bytes([ERR_MESSAGE_3]))
    host, results, _ = _host(legacy_cred=True)
    key, _ = _run(host, ROBOT, robot())
    assert key == results[0].key_id and results[0].sizes[2] == 19
    assert results[0].identity == {"bind": "legacy"}


def test_foreign_frames_are_ignored():
    host, _, _ = _host()
    assert host.handle(ROBOT, b"") is None
    assert host.handle(ROBOT, b"\xa0\x05hello") is None  # a `dotbot swarm message`
    assert host.handle(ROBOT, b"\x10\x05Hello") is None


def test_events_carry_no_secrets():
    from events import clean, parse_robot_log

    events = []
    host = ResponderSessions(log=lambda _m: None, on_event=events.append)
    robot = Robot(session=0x21)
    f1 = robot.message_1()
    m2 = host.handle(ROBOT, f1)
    host.handle(ROBOT, f1)  # a resent message_1
    robot.finish(host.handle(ROBOT, robot.message_3(m2)))
    assert [e["ev"] for e in events] == ["m1", "m2", "resend", "m3", "m4", "ok"]
    ok = events[-1]
    assert ok["dev"] == f"{ROBOT:016X}" and ok["s"] == "21" and ok["resent_m1"] == 1
    assert ok["sizes"] == [37, 45, 28, 9] and len(ok["key"]) == 8
    assert (ok["kid"], ok["pk"], ok["bind"]) == (f"{ROBOT:016X}", identity.fingerprint(ROBOT), "ok")
    secrets = {bytes(robot.prk_out).hex()}
    sec = robot.initiator.edhoc_exporter(0, [], 16)
    salt = robot.initiator.edhoc_exporter(1, [], 8)
    secrets |= {bytes(sec).hex(), bytes(salt).hex()}
    for e in events:
        assert clean(e) == e, e  # nothing outside the allowed keys
        text = repr(e).lower()
        assert not any(x in text for x in secrets), e
    assert "secret" not in clean({"ev": "ok", "secret": "00"})
    assert "key" not in clean({"ev": "ok", "key": "00" * 16})  # only a 4-byte fingerprint

    line = "hs 6 s=03: OK m1=37 m2=45 m3=19 m4=9 tx=1/1 t=1490ms cpu=402ms key=e89ddb1e"
    e = parse_robot_log(ROBOT, line)
    assert e["ev"] == "robot_ok" and e["cpu_ms"] == 402 and e["t_ms"] == 1490
    assert e["key"] == "e89ddb1e" and e["s"] == "03" and e["run"] == 6
    e = parse_robot_log(ROBOT, "hs 7 s=04: no m4, resend m3 (2/4)")
    assert (e["ev"], e["msg"], e["n"], e["of"]) == ("robot_resend", 3, 2, 4)
    e = parse_robot_log(ROBOT, "hs 8 s=05: FAIL no m2 after 4 sends")
    assert e["ev"] == "robot_fail" and e["reason"] == "no m2 after 4 sends"
    assert parse_robot_log(ROBOT, "lakers-initiator: EDHOC initiator") is None


class Clock:
    def __init__(self):
        self.t = 100.0

    def __call__(self):
        return self.t


def test_trigger_one_robot_and_rate_limit():
    clock = Clock()
    tr = Triggers(clock=clock)
    frames, events, _ = tr.command({"cmd": "handshake", "target": f"{ROBOT:016X}"}, [ROBOT, OTHER])
    assert len(frames) == 1 and frames[0][0] == ROBOT
    kind, nonce, payload = decode(frames[0][1])
    assert kind == KIND_TRIGGER and payload == b"" and len(frames[0][1]) == 3
    assert events == [{"dev": f"{ROBOT:016X}", "ev": "trigger", "nonce": f"{nonce:02X}", "all": False}]
    # the same robot again within 2 s: dropped; another robot: fine
    assert tr.command({"cmd": "handshake", "target": f"{ROBOT:016X}"}, [])[0] == []
    frames, _, _ = tr.command({"cmd": "handshake", "target": f"{OTHER:016X}"}, [])
    assert frames[0][0] == OTHER and decode(frames[0][1])[1] == (nonce + 1) & 0xFF
    clock.t += 2.0
    assert len(tr.command({"cmd": "handshake", "target": f"{ROBOT:016X}"}, [])[0]) == 1
    # malformed commands do nothing
    for bad in ({"cmd": "reset", "target": "all"}, {"cmd": "handshake", "target": "35DD"}, {"cmd": "handshake"}, "x"):
        assert tr.command(bad, [ROBOT])[:2] == ([], [])


def test_trigger_all():
    clock = Clock()
    tr = Triggers(clock=clock)
    frames, events, _ = tr.command({"cmd": "handshake", "target": "all"}, [OTHER, ROBOT])
    # one broadcast plus a unicast copy per known robot, all with the same nonce
    assert [d for d, _ in frames] == [BROADCAST, OTHER, ROBOT]
    assert len({f for _, f in frames}) == 1
    assert sorted(e["dev"] for e in events) == sorted([f"{ROBOT:016X}", f"{OTHER:016X}"])
    assert all(e["all"] for e in events)
    clock.t += 3.0  # under the 5 s "all" gap
    assert tr.command({"cmd": "handshake", "target": "all"}, [ROBOT])[0] == []
    clock.t += 2.0
    assert len(tr.command({"cmd": "handshake", "target": "all"}, [ROBOT])[0]) == 2


def test_trigger_burst_cap():
    clock = Clock()
    tr = Triggers(clock=clock, burst=3, burst_s=10.0)
    devs = [0x1000 + i for i in range(5)]
    sent = [bool(tr.command({"cmd": "handshake", "target": f"{d:016X}"}, [])[0]) for d in devs]
    assert sent == [True, True, True, False, False]
    clock.t += 10.0
    assert tr.command({"cmd": "handshake", "target": f"{devs[4]:016X}"}, [])[0]


def test_robot_trigger_and_identity_lines():
    from events import clean, parse_robot_log

    e = parse_robot_log(ROBOT, "hs 3 s=A1: trigger 7F")
    assert (e["ev"], e["nonce"], e["s"], e["run"]) == ("robot_trigger", "7F", "A1", 3)
    e = parse_robot_log(ROBOT, "identity: kid=35DDE85B43ECA461 pk=54f06044 derived in 93ms")
    assert (e["ev"], e["kid"], e["pk"], e["derive_ms"]) == ("robot_id", "35DDE85B43ECA461", "54f06044", 93)
    assert clean(e) == e


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"{len(tests)} tests passed")
