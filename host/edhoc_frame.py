# SPDX-License-Identifier: BSD-3-Clause
"""EDHOC Responder logic for the robot handshake, independent of the transport.

Frame layout, both directions (keep in sync with lakers-initiator/src/frame.rs):

    +------+------+---------+---------------------------+
    | 0xED | kind | session | EDHOC message (or error)  |
    +------+------+---------+---------------------------+

kind: 1..4 = message_1..message_4, 0x0F = error (one code byte, then optional
ASCII), 0x10 = trigger (host to robot, no payload: run one handshake now; the
third byte is then a nonce). The robot picks `session` for each handshake
attempt; the host echoes it.

`ResponderSessions.handle()` takes one uplink frame from one robot and returns
the frame to send back (or None). It is idempotent for retransmissions: a
repeated message_1 or message_3 gets the cached message_2 or message_4 again,
so a lost downlink costs one robot timeout, not the handshake.

`on_event`, when set, gets one small dict per step (message received or sent,
resend, OK, failure) for the live web view (host/events.py). Each message event
carries the whole frame it is about (`frame`, hex, header included) and its
direction (`dir`: up = robot to host, down = host to robot), so the page can draw
the handshake byte by byte. The derived secrets (PRK_out, OSCORE master secret
and salt) are added to the `ok` event only with `publish_secrets=True`
(responder.py --publish-secrets): acceptable for this demo only, because every
key involved is public demo material (see README, "Live page").
"""

from __future__ import annotations

import hashlib
import secrets
import time
from dataclasses import dataclass, field
from typing import Callable

import lakers

import identity

MAGIC = 0xED
HEADER_LEN = 3
KIND_M1, KIND_M2, KIND_M3, KIND_M4 = 1, 2, 3, 4
KIND_ERROR = 0x0F
KIND_TRIGGER = 0x10

# Mari broadcast address (marilib MARI_BROADCAST_ADDRESS).
BROADCAST = 0xFFFF_FFFF_FFFF_FFFF

# Error codes in a KIND_ERROR frame. Host -> robot:
ERR_MESSAGE_1 = 1  # host could not process message_1
ERR_MESSAGE_3 = 3  # host could not process or verify message_3
# Robot -> host:
ERR_ROBOT = {2: "robot rejected message_2", 4: "robot rejected message_4"}

# Max mari payload: a 255-byte radio frame minus the 21-byte mari header.
MAX_FRAME = 234

# The host's credential: the RFC 9529-style test CRED_R (as in lakers-selftest),
# identified by reference (kid). Each robot authenticates with its own per-device
# CRED_I (host/identity.py).
CRED_R = bytes.fromhex(
    "A2026008A101A5010202410A2001215820BBC34960526EA4D32E940CAD2A234148DDC21791"
    "A12AFBCBAC93622046DD44F02258204519E257236B2A0CE2023F0931F1F386CA7AFDA64FCD"
    "E0108C224C51EABF6072"
)
R = bytes.fromhex("72cc4761dbd4c78f758931aa589d348d1ef874a7e303ede2f140dcf3e6aa4aac")


def responder_credentials(
    src: int,
    id_cred_i: bytes | None = None,
    *,
    bind: bool = True,
) -> tuple[bytes, bytes, bytes | None]:
    """(R, CRED_R, CRED_I): the host's key and credential, and the credential
    robot `src` authenticates with. CRED_I is resolved from the ID_CRED_I of its
    message_3 (host/identity.py): the per-device CCS of the kid, which must equal
    `src` unless `bind` is False. None while `id_cred_i` is not known yet (message_1). Raises
    identity.IdentityError for an unacceptable ID_CRED_I."""
    cred_i = None
    if id_cred_i is not None:
        cred_i = identity.resolve_cred_i(src, id_cred_i, bind=bind)
    return R, CRED_R, cred_i


def encode(kind: int, session: int, payload: bytes = b"") -> bytes:
    frame = bytes([MAGIC, kind, session & 0xFF]) + bytes(payload)
    if len(frame) > MAX_FRAME:
        raise ValueError(f"frame of {len(frame)} B exceeds {MAX_FRAME} B")
    return frame


def decode(frame: bytes) -> tuple[int, int, bytes] | None:
    """(kind, session, payload), or None when the frame is not ours."""
    if len(frame) < HEADER_LEN or frame[0] != MAGIC:
        return None
    return frame[1], frame[2], bytes(frame[HEADER_LEN:])


def key_id(secret: bytes, salt: bytes) -> str:
    """First 4 bytes of SHA-256(master secret || master salt), as the robot logs it."""
    return hashlib.sha256(bytes(secret) + bytes(salt)).digest()[:4].hex()


@dataclass
class Result:
    """A completed handshake, as the host saw it."""

    src: int
    session: int
    sizes: tuple[int, int, int, int]
    m1_to_m3_ms: float  # first message_1 received -> message_3 received
    host_cpu_ms: float  # time spent in lakers on the host
    dup_m1: int
    dup_m3: int
    prk_out: bytes
    secret: bytes
    salt: bytes
    # identity.describe(): kid, pk (key fingerprint), bind (ok, mismatch, off).
    identity: dict = field(default_factory=dict)

    @property
    def key_id(self) -> str:
        return key_id(self.secret, self.salt)


@dataclass
class _Session:
    responder: object
    message_1: bytes
    message_2: bytes
    t_m1: float
    cpu: float
    dup_m1: int = 0
    message_3: bytes | None = None
    message_4: bytes | None = None
    dup_m3: int = 0


@dataclass
class ResponderSessions:
    """One lakers-python Responder per (robot address, session)."""

    log: Callable[[str], None] = print
    on_result: Callable[[Result], None] | None = None
    on_event: Callable[[dict], None] | None = None
    credentials: Callable[..., tuple[bytes, bytes, bytes | None]] = responder_credentials
    clock: Callable[[], float] = time.monotonic
    sessions: dict[tuple[int, int], _Session] = field(default_factory=dict)
    # Identity (host/identity.py): require the kid to equal the radio source address.
    bind: bool = True
    # Add PRK_out and the OSCORE master secret and salt to the `ok` event (demo keys only).
    publish_secrets: bool = False

    def _event(self, src: int, session: int, ev: str, **fields) -> None:
        if self.on_event is not None:
            self.on_event({"dev": f"{src:016X}", "s": f"{session:02X}", "ev": ev, **fields})

    def handle(self, src: int, frame: bytes) -> bytes | None:
        decoded = decode(frame)
        if decoded is None:
            return None
        kind, session, payload = decoded
        tag = f"{src:016X} s={session:02X}"
        if kind == KIND_M1:
            return self._message_1(src, session, payload, tag)
        if kind == KIND_M3:
            return self._message_3(src, session, payload, tag)
        if kind == KIND_ERROR:
            code = payload[0] if payload else 0
            reason = ERR_ROBOT.get(code, f"robot error {code}")
            self.log(f"{tag}: {reason}")
            self._event(src, session, "fail", reason=reason, dir="up", frame=frame.hex())
            self.sessions.pop((src, session), None)
            return None
        self.log(f"{tag}: ignoring frame kind {kind}")
        return None

    def _message_1(self, src: int, session: int, m1: bytes, tag: str) -> bytes:
        key = (src, session)
        known = self.sessions.get(key)
        if known is not None and known.message_1 == m1:
            known.dup_m1 += 1
            self.log(f"{tag}: message_1 again (#{known.dup_m1 + 1}), resending message_2")
            reply = encode(KIND_M2, session, known.message_2)
            self._event(
                src, session, "resend", msg=1, n=known.dup_m1 + 1, size=len(m1),
                frame=encode(KIND_M1, session, m1).hex(), reply=reply.hex(),
            )
            return reply
        # Keep only the latest session per robot.
        for old in [k for k in self.sessions if k[0] == src]:
            del self.sessions[old]
        t_m1 = self.clock()
        self._event(src, session, "m1", size=len(m1), dir="up", frame=encode(KIND_M1, session, m1).hex())
        c0 = time.perf_counter()
        try:
            r, cred_r, _cred_i = self.credentials(src)
            responder = lakers.EdhocResponder(r=r, cred_r=cred_r)
            _c_i, _ead_1 = responder.process_message_1(m1)
            m2 = responder.prepare_message_2(lakers.CredentialTransfer.ByReference, None)
        except Exception as exc:  # lakers raises ValueError("EDHOCError::...")
            self.log(f"{tag}: message_1 rejected: {exc}")
            err = encode(KIND_ERROR, session, bytes([ERR_MESSAGE_1]))
            self._event(src, session, "fail", reason="message_1 rejected", at=1, dir="down", frame=err.hex())
            return err
        cpu = time.perf_counter() - c0
        self.sessions[key] = _Session(responder, bytes(m1), bytes(m2), t_m1, cpu)
        self.log(f"{tag}: message_1 ({len(m1)} B) -> message_2 ({len(m2)} B)")
        reply = encode(KIND_M2, session, m2)
        self._event(src, session, "m2", size=len(m2), cpu_ms=round(cpu * 1000, 2), dir="down", frame=reply.hex())
        return reply

    def _message_3(self, src: int, session: int, m3: bytes, tag: str) -> bytes | None:
        sess = self.sessions.get((src, session))
        if sess is None:
            self.log(f"{tag}: message_3 for an unknown session, ignored")
            return None
        if sess.message_4 is not None:
            if sess.message_3 == m3:
                sess.dup_m3 += 1
                self.log(f"{tag}: message_3 again (#{sess.dup_m3 + 1}), resending message_4")
                reply = encode(KIND_M4, session, sess.message_4)
                self._event(
                    src, session, "resend", msg=3, n=sess.dup_m3 + 1, size=len(m3),
                    frame=encode(KIND_M3, session, m3).hex(), reply=reply.hex(),
                )
                return reply
            self.log(f"{tag}: a different message_3 after completion, ignored")
            return None
        t_m3 = self.clock()
        self._event(src, session, "m3", size=len(m3), dir="up", frame=encode(KIND_M3, session, m3).hex())
        c0 = time.perf_counter()
        ident: dict = {}
        try:
            id_cred_i, _ead_3 = sess.responder.parse_message_3(m3)
            ident = identity.describe(src, id_cred_i, bind=self.bind)
            _r, _cred_r, valid_cred_i = self.credentials(
                src, bytes(id_cred_i), bind=self.bind
            )
            prk_out = sess.responder.verify_message_3(valid_cred_i)
            m4 = sess.responder.prepare_message_4()
            secret = sess.responder.edhoc_exporter(0, [], 16)
            salt = sess.responder.edhoc_exporter(1, [], 8)
        except Exception as exc:
            self.log(f"{tag}: message_3 rejected: {exc}")
            err = encode(KIND_ERROR, session, bytes([ERR_MESSAGE_3]))
            self._event(
                src, session, "fail", reason="message_3 rejected", at=3, dir="down", frame=err.hex(), **ident
            )
            del self.sessions[(src, session)]
            return err
        sess.cpu += time.perf_counter() - c0
        sess.message_3 = bytes(m3)
        sess.message_4 = bytes(m4)
        result = Result(
            src=src,
            session=session,
            sizes=(len(sess.message_1), len(sess.message_2), len(m3), len(m4)),
            m1_to_m3_ms=(t_m3 - sess.t_m1) * 1000,
            host_cpu_ms=sess.cpu * 1000,
            dup_m1=sess.dup_m1,
            dup_m3=sess.dup_m3,
            prk_out=bytes(prk_out),
            secret=bytes(secret),
            salt=bytes(salt),
            identity=ident,
        )
        if self.on_result is not None:
            self.on_result(result)
        reply = encode(KIND_M4, session, m4)
        self._event(src, session, "m4", size=len(m4), dir="down", frame=reply.hex())
        derived = {}
        if self.publish_secrets:
            derived = {
                "prk_out": result.prk_out.hex(),
                "oscore_secret": result.secret.hex(),
                "oscore_salt": result.salt.hex(),
            }
        self._event(
            src,
            session,
            "ok",
            sizes=list(result.sizes),
            ms=round(result.m1_to_m3_ms),
            host_cpu_ms=round(result.host_cpu_ms, 2),
            resent_m1=result.dup_m1,
            key=result.key_id,
            **ident,
            **derived,
        )
        return reply


@dataclass
class Triggers:
    """Turns a command from the live page into trigger frames for the robots.

    A command is `{"cmd": "handshake", "target": "<16 hex digits>" | "all"}`
    (dotbot-lake/<swarm>/cmd). Each accepted command gets a fresh nonce byte;
    the robot ignores a trigger whose nonce equals the last one it acted on, so
    "all" can go out both as a broadcast and unicast to every known robot
    without running twice. The page's buttons are open to every viewer, so the
    rate is capped: one trigger per robot per `min_gap_s`, one "all" per
    `all_gap_s`, and at most `burst` accepted commands per `burst_s` overall.
    """

    min_gap_s: float = 2.0
    all_gap_s: float = 5.0
    burst: int = 10
    burst_s: float = 10.0
    clock: Callable[[], float] = time.monotonic
    nonce: int = field(default_factory=lambda: secrets.randbelow(256))
    last: dict = field(default_factory=dict)  # robot address or "all" -> clock()
    recent: list = field(default_factory=list)  # clock() of accepted commands

    def _due(self, key, now: float) -> bool:
        t = self.last.get(key)
        gap = self.all_gap_s if key == "all" else self.min_gap_s
        return t is None or now - t >= gap

    def command(self, cmd: dict, known) -> tuple[list[tuple[int, bytes]], list[dict], str]:
        """(frames as (destination, frame), events, log line) for one command.

        `known`: the robot addresses the host knows of (for "all": unicast
        copies, and one event per robot)."""
        if not isinstance(cmd, dict) or cmd.get("cmd") != "handshake":
            return [], [], f"cmd: ignored {str(cmd)[:60]}"
        target = str(cmd.get("target", ""))
        now = self.clock()
        self.recent = [t for t in self.recent if now - t < self.burst_s]
        if len(self.recent) >= self.burst:
            return [], [], "cmd: rate limited (burst)"
        if target.lower() == "all":
            if not self._due("all", now):
                return [], [], "cmd: all, rate limited"
            devs = sorted(set(known))
            self.last["all"] = now
            for d in devs:
                self.last[d] = now
            dsts = [BROADCAST, *devs]
            everyone = True
        else:
            try:
                dev = int(target, 16)
            except ValueError:
                return [], [], f"cmd: bad target {target[:20]!r}"
            if len(target) != 16:
                return [], [], f"cmd: bad target {target[:20]!r}"
            if not self._due(dev, now):
                return [], [], f"cmd: {dev:016X}, rate limited"
            self.last[dev] = now
            devs, dsts, everyone = [dev], [dev], False
        self.recent.append(now)
        self.nonce = (self.nonce + 1) & 0xFF
        frame = encode(KIND_TRIGGER, self.nonce)
        events = [
            {"dev": f"{d:016X}", "ev": "trigger", "nonce": f"{self.nonce:02X}", "all": everyone,
             "dir": "down", "frame": frame.hex()}
            for d in devs
        ]
        who = "all" if everyone else f"{devs[0]:016X}"
        return [(d, frame) for d in dsts], events, f"cmd: trigger {self.nonce:02X} -> {who} ({len(devs)} robot(s))"
