# SPDX-License-Identifier: BSD-3-Clause
"""Live handshake events for the web view (responder.py --publish).

Topics, on the same broker the responder uses (`<swarm>` = swarm_id, or "any"):

    dotbot-lake/<swarm>/events      one JSON object per step, not retained
    dotbot-lake/<swarm>/last        the last finished handshake (ok or fail), retained
    dotbot-lake/<swarm>/last/<dev>  the same, per robot, retained (a new page shows every robot's result)
    dotbot-lake/<swarm>/responder   {"online": true|false, ...}, retained; the
                                    broker publishes the offline one as the will
    dotbot-lake/<swarm>/seq/<dev>   {"v", "dev", "s", "events": [...]}, retained: every event
                                    of the robot's last handshake (trigger to result), so a
                                    page opened later can draw its sequence
    dotbot-lake/<swarm>/robots      {"robots": {"<dev>": {kid, pk, derive_ms}}, "t"},
                                    retained: the robots the host knows of (joined
                                    or recently heard), idle ones included
    dotbot-lake/<swarm>/pos/<dev>   the robot's last pos / robot_pos event, retained
    dotbot-lake/<swarm>/zones       the charger's state (host/zones.py Charger.state()),
                                    retained: field, zones, allow lists, open and closed
                                    sessions, intruders, refused robots
    dotbot-lake/<swarm>/lock        retained turn lock (host/turnlock.py): {viewers, holder, queue}
    dotbot-lake/<swarm>/lockev      {"ev": "rejected", "cid", "why"}, not retained
    dotbot-lake/<swarm>/cmd         read by the responder: {"cmd": "handshake",
                                    "target": "<dev>" | "all"} (edhoc_frame.Triggers) and
                                    {"cmd": "setpos", "target": "<dev>", "x": mm, "y": mm}
                                    (host/simpos.py) from the page's web login

Event fields (`ev` says which ones are present):

    v, t                 format version (1), Unix time in ms
    dev, s               robot address (16 hex digits), session byte (2 hex digits)
    ev                   m1 | m2 | m3 | m4 | resend | ok | fail | trigger   (host side)
                         pos (host: a setpos sent, or a STATUS position)
                         robot_ok | robot_resend | robot_fail | robot_trigger | robot_id
                         robot_pos | zone_left                           (robot log line)
    size, sizes          message size in bytes, or the four sizes m1..m4
    msg, n, of           which message was resent, the send number, the max sends
    ms, host_cpu_ms      first message_1 -> message_3 on the host, host time in lakers
    cpu_ms, t_ms, tx     robot: lakers time, whole handshake time, sends
    run, resent_m1       robot handshake counter, host-side duplicate message_1 count
    key                  first 4 bytes of SHA-256(OSCORE master secret || salt)
    reason, at           why a handshake failed, at which message
    x, y, pos_src        robot position, integer mm in the site frame (pos, robot_pos,
                         intrusion); pos_src = sim (simulated, host/simpos.py) or lh2
    nonce, all           trigger (host sent a trigger frame; all = for every robot)
                         and robot_trigger (the robot started a handshake for it)
    derive_ms            robot_id (the robot's boot line: kid, pk, identity derive time)
    kid, pk, bind        ok / fail at message_3: the robot's identity (host/identity.py):
                         kid (16 hex digits), pk (4-byte public key fingerprint),
                         bind = ok (kid == address) | mismatch | off | unknown
    dir, frame           m1..m4, trigger, fail (when a frame went out or came in): the
                         whole frame in hex, header [0xED, kind, session] included, and
                         its direction, up (robot to host) or down (host to robot)
    reply                resend: the cached reply frame sent again (hex, direction down)
    prk_out, oscore_secret, oscore_salt
                         ok, ONLY with secrets=True (responder.py --publish-secrets):
                         the derived PRK_out, OSCORE master secret and salt, in hex

`clean()` keeps only these keys. The three secrets pass only when the publisher
is created with secrets=True. That is acceptable for this demo only: every key in
the handshake is public demo material (the RFC 9529-style test key of the
responder, robot keys derived from DEMO_MASTER in identity.py). Turn it off
before any real key is used (for example ELA with a real W).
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
POS_SRC = {"sim", "lh2"}
POSITION = {"pos", "robot_pos"}
FINAL = {"ok", "fail", "robot_ok", "robot_fail"}
# Raw frames (public: they travel over the radio in clear) and their direction.
FRAMES = {"frame": 2 * 234, "reply": 2 * 234}  # key -> max hex length (MAX_FRAME bytes)
DIRS = {"up", "down"}
# The derived secrets, hex length; only with clean(..., secrets=True).
SECRETS = {"prk_out": 64, "oscore_secret": 32, "oscore_salt": 16}

_HEX = re.compile(r"^[0-9a-f]{8}$")
_HEXSTR = re.compile(r"^(?:[0-9a-f]{2})+$")


def clean(event: dict, secrets: bool = False) -> dict:
    """The event with only allowed keys, a 4-byte key and a short reason; frames
    only as bounded hex, and the derived secrets only when `secrets` is True."""
    out = {k: v for k, v in event.items() if k in ALLOWED}
    if "key" in out and not _HEX.match(str(out["key"])):
        del out["key"]
    if "pk" in out and not _HEX.match(str(out["pk"])):
        del out["pk"]
    if "reason" in out:
        out["reason"] = str(out["reason"])[:80]
    if event.get("pos_src") in POS_SRC:
        out["pos_src"] = event["pos_src"]
    if event.get("dir") in DIRS:
        out["dir"] = event["dir"]
    for k, maxlen in FRAMES.items():
        v = event.get(k)
        if isinstance(v, str) and len(v) <= maxlen and _HEXSTR.match(v):
            out[k] = v
    if secrets:
        for k, n in SECRETS.items():
            v = event.get(k)
            if isinstance(v, str) and len(v) == n and _HEXSTR.match(v):
                out[k] = v
    return out


class Sequences:
    """Every event of each robot's current handshake, for dotbot-lake/<swarm>/seq/<dev>.

    A trigger starts a new list; the first event with a session byte names it, and
    an event of another session (a handshake without a trigger) starts over. Events
    without a session (robot_id) are skipped."""

    MAX = 40

    def __init__(self):
        self.by_dev: dict[str, dict] = {}

    def add(self, event: dict) -> dict | None:
        """Record a cleaned event; the robot's whole sequence when it is final, else None."""
        dev = event.get("dev")
        if dev is None:
            return None
        if event.get("ev") == "trigger":
            self.by_dev[dev] = {"v": 1, "dev": dev, "s": None, "events": [event]}
            return None
        s = event.get("s")
        if s is None:
            return None
        seq = self.by_dev.get(dev)
        if seq is None or (seq["s"] is not None and seq["s"] != s):
            seq = self.by_dev[dev] = {"v": 1, "dev": dev, "s": s, "events": []}
        seq["s"] = s
        if len(seq["events"]) < self.MAX:
            seq["events"].append(event)
        return seq if event.get("ev") in FINAL else None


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

_POS = re.compile(r"^pos x=(\d+) y=(\d+)(?: seq=\d+)? \((sim|lh2)\)$")
_ZONE_LEFT = re.compile(r"^zone (\w+): left at ")

_IDENTITY = re.compile(r"^identity: kid=([0-9A-Fa-f]{16}) pk=([0-9a-f]{8}) derived in (\d+)ms")


def parse_robot_log(src: int, line: str) -> dict | None:
    """An event from one lakers-initiator log line, or None for other lines."""
    line = line.strip()
    for pattern, build in _ROBOT:
        m = pattern.match(line)
        if m:
            return {"dev": f"{src:016X}", "s": m[2].upper(), "run": int(m[1]), **build(m)}
    m = _POS.match(line)
    if m:
        return {"dev": f"{src:016X}", "ev": "robot_pos", "x": int(m[1]), "y": int(m[2]), "pos_src": m[3]}
    m = _ZONE_LEFT.match(line)
    if m:
        return {"dev": f"{src:016X}", "ev": "zone_left", "zone": m[1]}
    m = _IDENTITY.match(line)
    if m:
        return {"dev": f"{src:016X}", "ev": "robot_id", "kid": m[1].upper(), "pk": m[2], "derive_ms": int(m[3])}
    return None


class EventPublisher:
    """Publishes events with its own paho client (same broker and login as mari)."""

    def __init__(
        self, host, port, use_tls, username, password, swarm_id, insecure=False, on_command=None, secrets=False,
        on_retained_pos=None,
    ):
        import paho.mqtt.client as mqtt

        self.on_command = on_command
        self.secrets = secrets
        self.sequences = Sequences()
        self.robots_payload = None
        self.zones_payload = None
        self.on_retained_pos = on_retained_pos  # (event) for each retained pos/<dev> found at start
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
        print(f"publishing events on {self.base}/events" + (" (with the derived secrets)" if secrets else ""))

    def _on_connect(self, client, _userdata, _flags, reason_code, _props=None):
        if reason_code.is_failure:
            print(f"event publisher: broker refused: {reason_code}", file=sys.stderr)
            return
        online = {"online": True, "t": int(time.time() * 1000)}
        client.publish(f"{self.base}/responder", json.dumps(online), qos=1, retain=True)
        if self.on_command is not None:
            client.subscribe(f"{self.base}/cmd", qos=0)
        if self.on_retained_pos is not None:
            client.subscribe(f"{self.base}/pos/+", qos=0)

    def _on_message(self, _client, _userdata, msg):
        if msg.topic.startswith(f"{self.base}/pos/"):
            if msg.retain and self.on_retained_pos is not None and 0 < len(msg.payload) <= 512:
                try:
                    self.on_retained_pos(json.loads(msg.payload))
                except ValueError:
                    pass
            return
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

    def publish_zones(self, state: dict) -> None:
        """Retained charger state (Charger.state()); sent only on change."""
        payload = json.dumps(state, sort_keys=True, separators=(",", ":"))
        if payload == self.zones_payload:
            return
        self.zones_payload = payload
        self.client.publish(f"{self.base}/zones", payload, qos=1, retain=True)

    def publish_lock(self, state: dict) -> None:
        """Retained turn-lock state (host/turnlock.py); sent only on change."""
        payload = json.dumps(state, sort_keys=True, separators=(",", ":"))
        if payload == getattr(self, "lock_payload", None):
            return
        self.lock_payload = payload
        self.client.publish(f"{self.base}/lock", payload, qos=1, retain=True)

    def publish_lock_event(self, event: dict) -> None:
        """A turn-lock notice for one viewer, e.g. {"ev": "rejected", "cid", "why"}; not retained."""
        self.client.publish(f"{self.base}/lockev", json.dumps(event, separators=(",", ":")), qos=0)

    def publish(self, event: dict) -> None:
        event = clean({"v": 1, "t": int(time.time() * 1000), **event}, secrets=self.secrets)
        payload = json.dumps(event, separators=(",", ":"))
        self.client.publish(f"{self.base}/events", payload, qos=0)
        seq = self.sequences.add(event)
        if seq is not None:
            body = json.dumps(seq, separators=(",", ":"))
            self.client.publish(f"{self.base}/seq/{event['dev']}", body, qos=1, retain=True)
        if event.get("ev") in POSITION and "dev" in event:
            self.client.publish(f"{self.base}/pos/{event['dev']}", payload, qos=0, retain=True)
        if event.get("ev") in FINAL:
            self.client.publish(f"{self.base}/last", payload, qos=1, retain=True)
            if "dev" in event:
                self.client.publish(f"{self.base}/last/{event['dev']}", payload, qos=1, retain=True)

    def close(self) -> None:
        offline = json.dumps({"online": False, "t": int(time.time() * 1000)})
        self.client.publish(f"{self.base}/responder", offline, qos=1, retain=True).wait_for_publish(3)
        self.client.disconnect()
        self.client.loop_stop()
