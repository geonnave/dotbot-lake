# SPDX-License-Identifier: BSD-3-Clause
"""The charger (V) of the charging-zone demo, stage 1: plain LAKE, own allow list.

It sits in front of `edhoc_frame.ResponderSessions` without changing it:

    charger = Charger(sessions, load_zones("zones.toml"), on_event=...)
    reply = charger.handle(src, frame)        # instead of sessions.handle()
    charger.on_status(src, status_payload)    # every swarmit STATUS frame (1 Hz)

Zone request (robot to host, lakers-initiator `frame.rs`): message_1 of a LAKE
handshake in a `[0xED, 0x11, session, zone id, message_1]` frame; the rest of the
handshake is unchanged (kinds 2 to 4). The charger checks the robot's kid
(= device id, bound to its radio address by host/identity.py) against the zone's
allow list from zones.toml at message_3:

- allowed: message_4 goes back, and a charging session opens, billed to the kid;
- not allowed: the robot gets the usual message_3 error frame instead of
  message_4 (it never completes the handshake) and turns red.

`[0xED, 0x12, session, zone id]` from the robot closes the session (it was
carried out). The secure-side position in swarmit STATUS frames is the backup:
a robot with an open session seen outside the zone (rect + margin + hysteresis)
for `close_after_s` gets its session closed, and a robot seen inside the
rectangle with no session raises an intrusion (an unbilled robot at the charger),
once per entry; not while its zone handshake runs, nor within `close_after_s` of
its session closing (the 1 Hz STATUS position can lag the robot's exit).
(0, 0) is swarmit's "no fix" and is ignored, so uncalibrated robots never
intrude. With `intrude_after_s`, a robot must stay inside that long (with no
session and no handshake running) before it is flagged: simulated positions
(host/simpos.py) reach the charger the moment a robot is dropped on the map,
before the robot has had time to ask.

`state()` is a snapshot for the live page (events.py publishes it retained on
dotbot-lake/<swarm>/zones): the field, the zones and their allow lists, the open
sessions, the last closed ones, the robots flagged as intruders and the robots
refused and still in the zone.

Why the zone id rides in the framing and not in EAD_1: plain LAKE stage 1 needs
no EAD, RFC 9528 has no private-use EAD label range, and the decision does not
rest on the zone byte: it rests on the authenticated kid. The byte only says
which zone's allow list to apply. With ELA (stage 2) the request moves into
EAD_1 anyway.

Events (one dict each, to `on_event`; events.py publishes them):

    zone_request   dev, s, zone           a zone message_1 arrived
    session_open   dev, s, zone, kid      allowed: charging session billed to kid
    refused        dev, s, zone, reason   (+ kid when known) not allowed, unknown
                                          zone, or the handshake failed
    session_close  dev, s, zone, kid, why, dur_s
                                          why = left (robot said so), status (seen
                                          outside), superseded (asked again)
    zone_left      dev, zone              the robot is out (session closed as left or
                                          status, or a refused robot seen outside): its
                                          LED is blue again. The robot logs the same, but a
                                          log line can be lost on the radio
    intrusion      dev, zone, x, y        inside the rectangle, no session
                                          (`intrude_after_s`, default 0)

Positions are integer mm in the site frame. `register_event_keys()` adds the new
keys (zone, why, dur_s) to events.ALLOWED, so events.py needs no edit.
"""

from __future__ import annotations

import json
import time
import tomllib
from dataclasses import dataclass, field
from typing import Callable

from edhoc_frame import KIND_ERROR, KIND_M1, KIND_M3, KIND_M4, decode, encode

KIND_ZONE_M1 = 0x11
KIND_ZONE_EXIT = 0x12
# The frame the robot gets instead of message_4 when refused (edhoc_frame.ERR_MESSAGE_3),
# and instead of message_2 for an unknown zone (ERR_MESSAGE_1).
ERR_MESSAGE_1, ERR_MESSAGE_3 = 1, 3

# swarmit STATUS frame (swarmit 0.12.0 network_core main.c:359-391, protocol.py PayloadStatus):
# 0x80, device type, status, battery u16, x u32, y u32, ... little endian.
SWARMIT_STATUS = 0x80
STATUS_MIN_LEN = 13

EVENT_KEYS = {"zone", "why", "dur_s"}


@dataclass(frozen=True)
class Rect:
    x: int
    y: int
    w: int
    h: int

    def grow(self, d: int) -> "Rect":
        return Rect(self.x - d, self.y - d, self.w + 2 * d, self.h + 2 * d)

    def contains(self, x: int, y: int) -> bool:
        return self.x <= x < self.x + self.w and self.y <= y < self.y + self.h


@dataclass(frozen=True)
class Zone:
    name: str
    id: int
    rect: Rect
    margin_mm: int
    hysteresis_mm: int
    session_s: int | None = None
    allow: frozenset[int] = frozenset()

    @property
    def entry_area(self) -> Rect:
        return self.rect.grow(self.margin_mm)

    @property
    def exit_area(self) -> Rect:
        return self.rect.grow(self.margin_mm + self.hysteresis_mm)


def parse_field(text: str) -> dict | None:
    """The `field` rectangle of a zones.toml text, {x, y, w, h} in mm, or None."""
    f = tomllib.loads(text).get("field")
    if not isinstance(f, dict):
        return None
    return {k: int(f[k]) for k in ("x", "y", "w", "h")}


def parse_zones(text: str) -> dict[str, Zone]:
    """Every [zones.<name>] of a zones.toml text."""
    doc = tomllib.loads(text)
    zones: dict[str, Zone] = {}
    for name, z in doc.get("zones", {}).items():
        r = z["rect"]
        allow = set()
        for kid in z.get("allow", []):
            if not isinstance(kid, str) or len(kid) != 16:
                raise ValueError(f"zones.{name}.allow: {kid!r} is not a 16-hex-digit device id")
            allow.add(int(kid, 16))
        zone = Zone(
            name=name,
            id=int(z["id"]),
            rect=Rect(int(r["x"]), int(r["y"]), int(r["w"]), int(r["h"])),
            margin_mm=int(z.get("margin_mm", 0)),
            hysteresis_mm=int(z.get("hysteresis_mm", 0)),
            session_s=z.get("session_s"),
            allow=frozenset(allow),
        )
        if not 0 <= zone.id <= 255:
            raise ValueError(f"zones.{name}.id must fit one byte")
        if any(o.id == zone.id for o in zones.values()):
            raise ValueError(f"zones.{name}.id {zone.id} is used twice")
        zones[name] = zone
    return zones


def load_zones(path: str) -> dict[str, Zone]:
    with open(path, encoding="utf-8") as f:
        return parse_zones(f.read())


def parse_status(payload: bytes) -> tuple[int, int] | None:
    """(x, y) in mm from a swarmit STATUS payload, or None (not STATUS, or no fix)."""
    if len(payload) < STATUS_MIN_LEN or payload[0] != SWARMIT_STATUS:
        return None
    x = int.from_bytes(payload[5:9], "little")
    y = int.from_bytes(payload[9:13], "little")
    if x == 0 and y == 0:  # swarmit's "no fix" (controller.py format_position)
        return None
    return x, y


def register_event_keys() -> None:
    """Let events.clean() pass the zone keys (no edit to events.py)."""
    import events

    events.ALLOWED.update(EVENT_KEYS)


@dataclass
class Session:
    """One charging session: the billing record."""

    dev: int
    kid: str
    zone: str
    s: int
    start: float
    end: float | None = None
    why: str | None = None

    @property
    def dur_s(self) -> float:
        return round(((self.end if self.end is not None else time.time()) - self.start), 1)

    def record(self) -> dict:
        return {
            "kid": self.kid, "dev": f"{self.dev:016X}", "zone": self.zone, "s": f"{self.s:02X}",
            "start": self.start, "end": self.end, "dur_s": self.dur_s, "why": self.why,
        }


class Refusal(Exception):
    """Raised from the credentials hook: the kid is not on the zone's allow list."""


@dataclass
class Charger:
    sessions: object  # edhoc_frame.ResponderSessions
    zones: dict[str, Zone]
    on_event: Callable[[dict], None] | None = None
    log: Callable[[str], None] = print
    clock: Callable[[], float] = time.time
    close_after_s: float = 5.0
    intrude_after_s: float = 0.0
    billing_log: str | None = None  # JSON lines, one per closed session
    field_rect: dict | None = None  # zones.toml `field`, for state()
    keep_closed: int = 20

    pending: dict = field(default_factory=dict)  # (src, s) -> Zone, zone handshake running
    refusals: dict = field(default_factory=dict)  # (src, s) -> error frame (for a resent message_3)
    open: dict = field(default_factory=dict)  # src -> Session
    closed: list = field(default_factory=list)  # Session, oldest first
    outside_since: dict = field(default_factory=dict)  # src -> clock() first seen outside
    intruding: set = field(default_factory=set)  # (src, zone name) currently flagged
    closed_at: dict = field(default_factory=dict)  # src -> clock() of its last session close
    inside_since: dict = field(default_factory=dict)  # (src, zone name) -> clock() first seen inside, unbilled
    left_at: dict = field(default_factory=dict)  # src -> (zone name, clock()) of its last zone_left
    refused_now: dict = field(default_factory=dict)  # src -> (zone name, clock()), refused and not seen out yet
    version: int = 0  # bumped on every change state() shows

    def __post_init__(self):
        self.by_id = {z.id: z for z in self.zones.values()}
        self._current = None  # (src, zone) during a zone message_3
        self._denied = None  # reason, when the credentials hook refused
        self._result = None
        inner_credentials = self.sessions.credentials
        inner_on_result = self.sessions.on_result

        def credentials(src, id_cred_i=None, **kw):
            cur = self._current
            if cur is not None and id_cred_i is not None and cur[0] == src:
                import identity

                kid = identity.kid_from_id_cred(bytes(id_cred_i))
                claimed = int.from_bytes(kid, "big") if kid is not None and len(kid) == 8 else None
                if claimed not in cur[1].allow:
                    who = f"{claimed:016X}" if claimed is not None else "a non-device credential"
                    self._denied = "not on the allow list"
                    raise Refusal(f"{who} is not on the allow list of zone {cur[1].name}")
            return inner_credentials(src, id_cred_i, **kw)

        def on_result(result):
            self._result = result
            if inner_on_result is not None:
                inner_on_result(result)

        self.sessions.credentials = credentials
        self.sessions.on_result = on_result

    # -- events -----------------------------------------------------------

    def _event(self, ev: str, src: int, **fields) -> None:
        if self.on_event is not None:
            self.on_event({"dev": f"{src:016X}", "ev": ev, **fields})

    # -- frames -----------------------------------------------------------

    def handle(self, src: int, frame: bytes) -> bytes | None:
        """Like ResponderSessions.handle(), with the zone frames added."""
        decoded = decode(frame)
        if decoded is None:
            return None
        kind, s, payload = decoded
        key = (src, s)
        if kind == KIND_ZONE_M1:
            return self._zone_m1(src, s, payload)
        if kind == KIND_M3 and key in self.refusals:
            return self.refusals[key]
        if kind == KIND_M3 and key in self.pending:
            return self._zone_m3(src, s, frame)
        if kind == KIND_ZONE_EXIT:
            sess = self.open.get(src)
            if sess is not None and sess.s == s:
                self._close(src, "left")
            return None
        return self.sessions.handle(src, frame)

    def _zone_m1(self, src: int, s: int, payload: bytes) -> bytes | None:
        if not payload:
            return None
        zone = self.by_id.get(payload[0])
        key = (src, s)
        if zone is None:
            self.log(f"{src:016X} s={s:02X}: zone request for unknown zone {payload[0]}")
            err = encode(KIND_ERROR, s, bytes([ERR_MESSAGE_1]))
            self._event("refused", src, s=f"{s:02X}", zone=str(payload[0]), reason="unknown zone")
            return err
        if key not in self.pending:
            # A new request: forget older ones of this robot; a robot that asks
            # again while it holds a session starts a new one.
            for old in [k for k in self.pending if k[0] == src]:
                del self.pending[old]
            for old in [k for k in self.refusals if k[0] == src]:
                del self.refusals[old]
            if src in self.open:
                self._close(src, "superseded")
            self.pending[key] = zone
            self._restart_intrusion_clock(src)
            self.log(f"{src:016X} s={s:02X}: zone request, {zone.name}")
            self._event("zone_request", src, s=f"{s:02X}", zone=zone.name)
        return self.sessions.handle(src, encode(KIND_M1, s, payload[1:]))

    def _zone_m3(self, src: int, s: int, frame: bytes) -> bytes | None:
        key = (src, s)
        zone = self.pending[key]
        self._current, self._denied, self._result = (src, zone), None, None
        try:
            reply = self.sessions.handle(src, frame)
        finally:
            self._current = None
        decoded = decode(reply) if reply is not None else None
        if decoded is not None and decoded[0] == KIND_M4 and self._result is not None:
            del self.pending[key]
            kid = self._result.identity.get("kid", f"{src:016X}")
            self._open(src, s, zone, kid)
            return reply
        if decoded is not None and decoded[0] == KIND_ERROR:
            del self.pending[key]
            self.refusals[key] = reply
            reason = self._denied or "authentication failed"
            self.log(f"{src:016X} s={s:02X}: zone {zone.name} refused: {reason}")
            self.refused_now[src] = (zone.name, self.clock())
            self._restart_intrusion_clock(src)
            self.version += 1
            self._event("refused", src, s=f"{s:02X}", zone=zone.name, reason=reason)
        return reply

    def _left(self, src: int, zone: str) -> None:
        self.left_at[src] = (zone, self.clock())
        self.version += 1
        self._event("zone_left", src, zone=zone)

    def _restart_intrusion_clock(self, src: int) -> None:
        for flag in [f for f in self.inside_since if f[0] == src]:
            del self.inside_since[flag]

    # -- sessions ---------------------------------------------------------

    def _open(self, src: int, s: int, zone: Zone, kid: str) -> None:
        sess = Session(dev=src, kid=kid, zone=zone.name, s=s, start=self.clock())
        self.open[src] = sess
        self.version += 1
        self.refused_now.pop(src, None)
        self.outside_since.pop(src, None)
        self.intruding.discard((src, zone.name))
        self.log(f"{src:016X} s={s:02X}: charging session open in {zone.name}, billed to {kid}")
        self._event("session_open", src, s=f"{s:02X}", zone=zone.name, kid=kid)

    def _close(self, src: int, why: str) -> None:
        sess = self.open.pop(src, None)
        if sess is None:
            return
        sess.end, sess.why = self.clock(), why
        self.closed_at[src] = sess.end
        self.closed.append(sess)
        del self.closed[: -self.keep_closed]
        self.version += 1
        self.outside_since.pop(src, None)
        self.log(
            f"{src:016X} s={sess.s:02X}: charging session closed ({why}), "
            f"{sess.dur_s} s billed to {sess.kid}"
        )
        self._event(
            "session_close", src, s=f"{sess.s:02X}", zone=sess.zone, kid=sess.kid, why=why, dur_s=sess.dur_s
        )
        if why != "superseded":
            self._left(src, sess.zone)
        if self.billing_log:
            with open(self.billing_log, "a", encoding="utf-8") as f:
                f.write(json.dumps(sess.record()) + "\n")

    # -- STATUS positions -------------------------------------------------

    def on_status(self, src: int, payload: bytes) -> None:
        pos = parse_status(payload)
        if pos is not None:
            self.on_position(src, *pos)

    def on_position(self, src: int, x: int, y: int) -> None:
        """A secure-side position (mm): intrusion check and the backup session close."""
        now = self.clock()
        sess = self.open.get(src)
        # A zone handshake running, or a session closed moments ago (STATUS is
        # 1 Hz, so its position can lag the robot's exit): not an intruder yet.
        requesting = any(k[0] == src for k in self.pending)
        requesting |= now - self.closed_at.get(src, float("-inf")) < self.close_after_s
        refused = self.refused_now.get(src)
        for zone in self.zones.values():
            flag = (src, zone.name)
            if refused is not None and refused[0] == zone.name and not zone.exit_area.contains(x, y):
                self.refused_now.pop(src, None)
                self.version += 1
                self._left(src, zone.name)
            if zone.rect.contains(x, y):
                billed = sess is not None and sess.zone == zone.name
                if billed or requesting:
                    self.inside_since.pop(flag, None)
                elif flag not in self.intruding:
                    t0 = self.inside_since.setdefault(flag, now)
                    if now - t0 >= self.intrude_after_s:
                        self.intruding.add(flag)
                        self.version += 1
                        self.log(f"{src:016X}: intrusion in {zone.name} at ({x}, {y}), no session")
                        self._event("intrusion", src, zone=zone.name, x=x, y=y)
            else:
                self.inside_since.pop(flag, None)
                if flag in self.intruding:
                    self.intruding.discard(flag)
                    self.version += 1
            if sess is not None and sess.zone == zone.name:
                if zone.exit_area.contains(x, y):
                    self.outside_since.pop(src, None)
                else:
                    t0 = self.outside_since.setdefault(src, now)
                    if now - t0 >= self.close_after_s:
                        self._close(src, "status")


    def load_billing(self) -> None:
        """The last closed sessions from the billing log, so the page's list survives a restart."""
        if not self.billing_log:
            return
        try:
            with open(self.billing_log, encoding="utf-8") as f:
                lines = f.readlines()[-self.keep_closed:]
        except OSError:
            return
        for line in lines:
            try:
                r = json.loads(line)
                self.closed.append(Session(
                    dev=int(r["dev"], 16), kid=r["kid"], zone=r["zone"], s=int(r["s"], 16),
                    start=float(r["start"]), end=float(r["end"]), why=r.get("why"),
                ))
            except (ValueError, KeyError, TypeError):
                continue

    def busy(self, src: int) -> bool:
        """A zone handshake of this robot is running."""
        return any(k[0] == src for k in self.pending)

    def robot_left(self, src: int) -> None:
        """The robot logged that it left a zone (its LED is blue again)."""
        if self.refused_now.pop(src, None) is not None:
            self.version += 1
        for flag in [f for f in self.intruding if f[0] == src]:
            self.intruding.discard(flag)
            self.version += 1

    # -- live page --------------------------------------------------------

    def state(self) -> dict:
        """Snapshot for dotbot-lake/<swarm>/zones (retained). Times in ms."""
        ms = lambda t: int(t * 1000)  # noqa: E731
        return {
            "v": 1,
            "field": self.field_rect,
            "zones": [
                {
                    "name": z.name, "id": z.id,
                    "rect": {"x": z.rect.x, "y": z.rect.y, "w": z.rect.w, "h": z.rect.h},
                    "margin_mm": z.margin_mm, "hysteresis_mm": z.hysteresis_mm,
                    "allow": [f"{a:016X}" for a in sorted(z.allow)],
                }
                for z in self.zones.values()
            ],
            "open": [
                {"dev": f"{x.dev:016X}", "kid": x.kid, "zone": x.zone, "s": f"{x.s:02X}", "start_ms": ms(x.start)}
                for x in self.open.values()
            ],
            "closed": [
                {
                    "dev": f"{x.dev:016X}", "kid": x.kid, "zone": x.zone, "s": f"{x.s:02X}",
                    "start_ms": ms(x.start), "end_ms": ms(x.end), "dur_s": x.dur_s, "why": x.why,
                }
                for x in self.closed
            ],
            "intruding": [{"dev": f"{d:016X}", "zone": z} for d, z in sorted(self.intruding)],
            # the last time each robot left a zone (zone_left is not retained, this is)
            "left": [{"dev": f"{d:016X}", "zone": z, "t": ms(t)} for d, (z, t) in sorted(self.left_at.items())],
            "refused": [{"dev": f"{d:016X}", "zone": z, "t": ms(t)} for d, (z, t) in sorted(self.refused_now.items())],
        }


def add_arguments(parser, default_path: str) -> None:
    parser.add_argument(
        "--zones",
        default=default_path,
        help="charging zones and allow lists (default: zones.toml of the repository, when present)",
    )
    parser.add_argument("--no-zones", action="store_true", help="no charger: zone requests go unanswered")
    parser.add_argument("--billing-log", help="append one JSON line per closed charging session to this file")


def from_args(args, sessions, *, log=print, on_event=None, intrude_after_s=0.0) -> Charger | None:
    """The Charger for responder.py's flags, or None (no zones file, or --no-zones)."""
    import os

    if args.no_zones or not args.zones or not os.path.exists(args.zones):
        return None
    with open(args.zones, encoding="utf-8") as f:
        text = f.read()
    zones = parse_zones(text)
    if on_event is not None:
        register_event_keys()
    charger = Charger(
        sessions, zones, on_event=on_event, log=log, billing_log=args.billing_log,
        field_rect=parse_field(text), intrude_after_s=intrude_after_s,
    )
    charger.load_billing()
    for z in zones.values():
        allow = ", ".join(f"{a:016X}" for a in sorted(z.allow)) or "nobody"
        log(f"charger: zone {z.name} (id {z.id}) rect {z.rect}, allow {allow}")
    return charger
