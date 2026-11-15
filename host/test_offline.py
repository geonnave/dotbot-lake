#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Offline test: the host responder against a lakers-python Initiator.

No radio, no broker. A lakers-python Initiator plays the robot, with the
robot's credentials and framing, and feeds its frames to the same
ResponderSessions that host/responder.py uses. Proves the framing, the
retransmission handling and that CRED_I / CRED_R match on both sides.

    python host/test_offline.py        # or: python -m pytest host/test_offline.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import lakers  # noqa: E402

from edhoc_frame import (  # noqa: E402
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


class Robot:
    """The robot's side of lakers-initiator, in lakers-python."""

    def __init__(self, session: int, cred_i: bytes = CRED_I, i: bytes = I):
        self.session = session
        self.cred_i, self.i = cred_i, i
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


def _host():
    results, logs = [], []
    return ResponderSessions(log=logs.append, on_result=results.append), results, logs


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
    assert ok["sizes"] == [37, 45, 19, 9] and len(ok["key"]) == 8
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


if __name__ == "__main__":
    tests = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    for test in tests:
        test()
        print(f"PASS {test.__name__}")
    print(f"{len(tests)} tests passed")
