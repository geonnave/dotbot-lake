# SPDX-License-Identifier: BSD-3-Clause
"""Live handshake events for the web view (responder.py --publish).

Topics, on the same broker the responder uses (`<swarm>` = swarm_id, or "any"):

    dotbot-lake/<swarm>/events      one JSON object per step, not retained
    dotbot-lake/<swarm>/last        the last finished handshake (ok or fail), retained
    dotbot-lake/<swarm>/last/<dev>  the same, per robot, retained (a new page shows every robot's result)
    dotbot-lake/<swarm>/responder   {"online": true|false, ...}, retained; the
                                    broker publishes the offline one as the will
    dotbot-lake/<swarm>/robots      {"robots": {"<dev>": {kid, pk, derive_ms}}, "t"},
                                    retained: the robots the host knows of (joined
                                    or recently heard), idle ones included
    dotbot-lake/<swarm>/cmd         read by the responder: {"cmd": "handshake",
                                    "target": "<dev>" | "all"} from the page's
                                    operator login (edhoc_frame.Triggers)

Event fields (`ev` says which ones are present):

    v, t                 format version (1), Unix time in ms
    dev, s               robot address (16 hex digits), session byte (2 hex digits)
    ev                   m1 | m2 | m3 | m4 | resend | ok | fail | trigger   (host side)
                         robot_ok | robot_resend | robot_fail | robot_trigger | robot_id
                                                                         (robot log line)
    size, sizes          message size in bytes, or the four sizes m1..m4
    msg, n, of           which message was resent, the send number, the max sends
    ms, host_cpu_ms      first message_1 -> message_3 on the host, host time in lakers
    cpu_ms, t_ms, tx     robot: lakers time, whole handshake time, sends
    run, resent_m1       robot handshake counter, host-side duplicate message_1 count
    key                  first 4 bytes of SHA-256(OSCORE master secret || salt)
    reason, at           why a handshake failed, at which message
    x, y                 optional robot position (LH2, metres), for the map layout later
    nonce, all           trigger (host sent a trigger frame; all = for every robot)
                         and robot_trigger (the robot started a handshake for it)
    derive_ms            robot_id (the robot's boot line: kid, pk, identity derive time)
    kid, pk, bind        ok / fail at message_3: the robot's identity (host/identity.py):
                         kid (16 hex digits), pk (4-byte public key fingerprint),
                         bind = ok (kid == address) | mismatch | off | legacy

`clean()` keeps only these keys, so nothing else (and never PRK_out, the OSCORE
master secret or the salt) can leave the host.
"""

from __future__ import annotations

import json
import re
import ssl
import sys
import time
import uuid

TOPIC_ROOT = "dotbot-lake"

ALLOWED = {
    "v", "t", "dev", "s", "ev", "size", "sizes", "msg", "n", "of", "ms", "host_cpu_ms",
    "cpu_ms", "t_ms", "tx", "run", "resent_m1", "key", "reason", "at", "x", "y",
    "kid", "pk", "bind", "nonce", "all", "derive_ms",
}
FINAL = {"ok", "fail", "robot_ok", "robot_fail"}

_HEX = re.compile(r"^[0-9a-f]{8}$")


def clean(event: dict) -> dict:
    """The event with only allowed keys, a 4-byte key and a short reason."""
    out = {k: v for k, v in event.items() if k in ALLOWED}
    if "key" in out and not _HEX.match(str(out["key"])):
        del out["key"]
    if "pk" in out and not _HEX.match(str(out["pk"])):
        del out["pk"]
    if "reason" in out:
        out["reason"] = str(out["reason"])[:80]
    return out


_ROBOT = [
    (
        re.compile(
            r"^hs (\d+) s=([0-9A-Fa-f]{2}): OK m1=(\d+) m2=(\d+) m3=(\d+) m4=(\d+) "
            r"tx=(\d+/\d+) t=(\d+)ms cpu=(\d+)ms key=([0-9a-f]{8})"
        ),
        lambda m: {
            "ev": "robot_ok",
            "sizes": [int(m[i]) for i in (3, 4, 5, 6)],
            "tx": m[7],
            "t_ms": int(m[8]),
            "cpu_ms": int(m[9]),
            "key": m[10],
        },
    ),
    (
        re.compile(r"^hs (\d+) s=([0-9A-Fa-f]{2}): no m(\d), resend m(\d) \((\d+)/(\d+)\)"),
        lambda m: {"ev": "robot_resend", "msg": int(m[4]), "n": int(m[5]), "of": int(m[6])},
    ),
    (
        re.compile(r"^hs (\d+) s=([0-9A-Fa-f]{2}): FAIL (.*)$"),
        lambda m: {"ev": "robot_fail", "reason": m[3]},
    ),
    (
        re.compile(r"^hs (\d+) s=([0-9A-Fa-f]{2}): trigger ([0-9A-Fa-f]{2})$"),
        lambda m: {"ev": "robot_trigger", "nonce": m[3].upper()},
    ),
]

_IDENTITY = re.compile(r"^identity: kid=([0-9A-Fa-f]{16}) pk=([0-9a-f]{8}) derived in (\d+)ms")


def parse_robot_log(src: int, line: str) -> dict | None:
    """An event from one lakers-initiator log line, or None for other lines."""
    line = line.strip()
    for pattern, build in _ROBOT:
        m = pattern.match(line)
        if m:
            return {"dev": f"{src:016X}", "s": m[2].upper(), "run": int(m[1]), **build(m)}
    m = _IDENTITY.match(line)
    if m:
        return {"dev": f"{src:016X}", "ev": "robot_id", "kid": m[1].upper(), "pk": m[2], "derive_ms": int(m[3])}
    return None


class EventPublisher:
    """Publishes events with its own paho client (same broker and login as mari)."""

    def __init__(self, host, port, use_tls, username, password, swarm_id, insecure=False, on_command=None):
        import paho.mqtt.client as mqtt

        self.on_command = on_command
        self.robots_payload = None
        self.base = f"{TOPIC_ROOT}/{(swarm_id or 'any').lower()}"
        self.client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION2,
            client_id=f"dotbot-lake-responder-{uuid.uuid4().hex[:8]}",
            protocol=mqtt.MQTTProtocolVersion.MQTTv5,
        )
        if username is not None:
            self.client.username_pw_set(username, password)
        if use_tls:
            context = None
            if insecure:
                context = ssl.create_default_context()
                context.check_hostname = False
                context.verify_mode = ssl.CERT_NONE
            self.client.tls_set_context(context)
        self.client.will_set(
            f"{self.base}/responder", json.dumps({"online": False}), qos=1, retain=True
        )
        self.client.on_connect = self._on_connect
        self.client.on_message = self._on_message
        self.client.connect_async(host, port, 30)
        self.client.loop_start()
        print(f"publishing events on {self.base}/events")

    def _on_connect(self, client, _userdata, _flags, reason_code, _props=None):
        if reason_code.is_failure:
            print(f"event publisher: broker refused: {reason_code}", file=sys.stderr)
            return
        online = {"online": True, "t": int(time.time() * 1000)}
        client.publish(f"{self.base}/responder", json.dumps(online), qos=1, retain=True)
        if self.on_command is not None:
            client.subscribe(f"{self.base}/cmd", qos=0)

    def _on_message(self, _client, _userdata, msg):
        if self.on_command is None or not msg.topic.endswith("/cmd") or len(msg.payload) > 512:
            return
        try:
            cmd = json.loads(msg.payload)
        except ValueError:
            return
        self.on_command(cmd)

    def publish_robots(self, robots: dict) -> None:
        """Retained list of known robots, {dev: {kid, pk, derive_ms}}; sent only on change."""
        payload = json.dumps({"v": 1, "robots": robots}, sort_keys=True, separators=(",", ":"))
        if payload == self.robots_payload:
            return
        self.robots_payload = payload
        self.client.publish(f"{self.base}/robots", payload, qos=1, retain=True)

    def publish(self, event: dict) -> None:
        event = clean({"v": 1, "t": int(time.time() * 1000), **event})
        payload = json.dumps(event, separators=(",", ":"))
        self.client.publish(f"{self.base}/events", payload, qos=0)
        if event.get("ev") in FINAL:
            self.client.publish(f"{self.base}/last", payload, qos=1, retain=True)
            if "dev" in event:
                self.client.publish(f"{self.base}/last/{event['dev']}", payload, qos=1, retain=True)

    def close(self) -> None:
        offline = json.dumps({"online": False, "t": int(time.time() * 1000)})
        self.client.publish(f"{self.base}/responder", offline, qos=1, retain=True).wait_for_publish(3)
        self.client.disconnect()
        self.client.loop_stop()
