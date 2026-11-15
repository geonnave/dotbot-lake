#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""EDHOC Responder (lakers-python) for the lakers-initiator robot app.

Connects to the swarm the way `dotbot swarm` does (conn and swarm_id from
./dotbot.toml, ./dotbot.local.toml, ~/.dotbot/dotbot.toml, the DOTBOT_* env
vars or the active site; --conn / --swarm-id override), listens for the
robot's uplink frames (mari DATA, next_proto DOTBOT_APP, first byte 0xED) and
answers each message_1 / message_3 with message_2 / message_4, unicast to the
robot that sent it.

    python host/responder.py                       # any robot
    python host/responder.py -d 35DDE85B43ECA461   # one robot
    python host/responder.py --publish             # also publish live events
                                                   # for the web view (events.py)
                                                   # and take its Run commands
    python host/responder.py --auto 10             # trigger every robot each 10 s
    python host/responder.py --publish --publish-secrets
                                                   # also publish PRK_out and the
                                                   # OSCORE master secret and salt
                                                   # (demo keys only, see README)
    python host/responder.py --zones zones.toml    # the charger (host/zones.py); the
                                                   # repository's zones.toml is the default
                                                   # (or one next to this file, on the server)

With --publish it also takes the page's map-mode drags, {"cmd": "setpos", ...},
and sends the robot a simulated position (host/simpos.py); a robot with a
real LH2 fix ignores it.

The robots run a handshake only when triggered: a Run command from the live
page (dotbot-lake/<swarm>/cmd, with --publish) or --auto. It does not touch
the robots' state otherwise: start the app with `dotbot swarm start` (or flash
with -s) and watch `dotbot swarm monitor` in another terminal for the robot's
side of each handshake.
"""

from __future__ import annotations

import argparse
import os
import re
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from edhoc_frame import MAGIC, Result, ResponderSessions, Triggers  # noqa: E402

# A robot without a session dropped inside a zone is flagged as an intruder after this long
# (it has time to ask first; simulated positions reach the charger before the robot asks).
INTRUDE_AFTER_S = 3.0
# A STATUS (LH2) position is published as a pos event when it moved this much, or this often.
POS_MOVE_MM, POS_EVERY_S = 10, 5.0

# A robot heard from (or listed by the gateway) within this long counts as known:
# it gets a copy of an "all" trigger and stays on the page's robot list.
KNOWN_FOR_S = 120


def resolve_connection(conn_flag: str | None, swarm_flag: str | None):
    """(conn, swarm_id, username, password), resolved like `dotbot swarm`."""
    try:
        from dotbot.config import load_discovered, resolve_source
        from dotbot.mqtt_tls import broker_credentials
    except ImportError:
        return resolve_without_pydotbot(conn_flag, swarm_flag)

    config = load_discovered()
    site = None
    try:  # the active site's [connection] is the lowest layer, as in the CLI
        from dotbot.cli._site import active_site

        class _Ctx:
            obj = {"config": config}

        site = active_site(_Ctx()).layer
    except Exception:  # pylint: disable=broad-except
        site = None
    conn = resolve_source("conn", flag=conn_flag, flag_name="--conn", config=config, site=site)
    swarm = resolve_source(
        "swarm_id", flag=swarm_flag, flag_name="--swarm-id", config=config, site=site
    )
    if conn.value is None:
        sys.exit("no conn: set it in dotbot.toml or pass --conn")
    credentials = broker_credentials(conn, logins=getattr(config, "login", None))
    if credentials.withheld:
        print(f"warning: {credentials.withheld}", file=sys.stderr)
    print(f"conn {conn.value} ({conn.source}), swarm {swarm.value} ({swarm.source})")
    return conn.value, swarm.value, credentials.username, credentials.password


def resolve_without_pydotbot(conn: str | None, swarm_id: str | None):
    """The server backend has no pydotbot (server/requirements.txt): flags and the
    DOTBOT_MQTT_USER / DOTBOT_MQTT_PASS variables only, and a login only over mqtts."""
    if not conn or not swarm_id:
        sys.exit("without pydotbot, pass --conn and --swarm-id")
    user, password = os.environ.get("DOTBOT_MQTT_USER"), os.environ.get("DOTBOT_MQTT_PASS")
    if user is not None and not conn.lower().startswith("mqtts://"):
        sys.exit("refusing to send DOTBOT_MQTT_USER / DOTBOT_MQTT_PASS over plain mqtt://")
    print(f"conn {conn} (--conn), swarm {swarm_id} (--swarm-id)")
    return conn, swarm_id, user, password


def insecure_requested() -> bool:
    try:
        from dotbot.mqtt_tls import insecure_requested as requested
    except ImportError:
        return False
    return requested()


def mari_config(conn: str, swarm_id: str | None) -> dict:
    """swarmit's own conn-string translation, as pydotbot does."""
    from swarmit.cli.main import DEFAULTS, _conn_to_config

    return {**DEFAULTS, **_conn_to_config(conn, swarm_id)}


def robot_log_line(payload: bytes) -> str | None:
    """The text of a swarmit SWARMIT_EVENT_LOG payload (the robot's log line)."""
    from dotbot_utils.protocol import Packet
    from swarmit.testbed.protocol import PayloadType

    try:
        packet = Packet.from_bytes(payload)
    except Exception:  # pylint: disable=broad-except
        return None
    if packet.payload_type != PayloadType.SWARMIT_EVENT_LOG:
        return None
    return bytes(packet.payload.data).decode("ascii", "replace")


def open_mari(cfg: dict, username, password, on_frame, on_log=None, on_seen=None, on_status=None):
    """A MarilibCloud (broker) or MarilibEdge (serial gateway) and its send function.

    `on_frame(src, next_proto, payload)` gets every NODE_DATA payload that
    starts with our magic byte; `on_log(src, line)`, if set, gets the robots'
    swarmit log lines (what `dotbot swarm monitor` shows); `on_seen(src)`, if
    set, every source address heard; `on_status(src, payload)`, if set, every
    swarmit STATUS payload (secure-side position, host/zones.py).
    """
    from marilib.mari_protocol import NextProto
    from marilib.model import EdgeEvent

    def on_event(event, data):
        if event != EdgeEvent.NODE_DATA:
            return
        payload = bytes(data.payload)
        if on_seen is not None:
            on_seen(data.header.source)
        if payload[:1] == bytes([MAGIC]):
            on_frame(data.header.source, data.header.next_proto, payload)
        elif on_status is not None and payload[:1] == b"\x80" and data.header.next_proto == NextProto.SWARMIT_TESTBED:
            on_status(data.header.source, payload)
        elif on_log is not None and data.header.next_proto == NextProto.SWARMIT_TESTBED:
            line = robot_log_line(payload)
            if line is not None:
                on_log(data.header.source, line)

    if cfg["adapter"] == "cloud":
        from marilib.communication_adapter import MQTTAdapter
        from marilib.marilib_cloud import MarilibCloud

        try:
            from dotbot.mqtt_tls import allow_unverified_broker
        except ImportError:  # no pydotbot: the broker certificate is always checked
            pass
        else:
            allow_unverified_broker()
        mari = MarilibCloud(
            on_event,
            MQTTAdapter(
                cfg["mqtt_host"],
                cfg["mqtt_port"],
                use_tls=cfg["mqtt_use_tls"],
                is_edge=False,
                username=username,
                password=password,
            ),
            int(cfg["swarmit_network_id"], 16),
        )
    else:
        from marilib.communication_adapter import SerialAdapter
        from marilib.marilib_edge import MarilibEdge

        mari = MarilibEdge(
            on_event,
            SerialAdapter(cfg["serial_port"], cfg["baudrate"]),
            metrics_probe_period=0,
        )

    def send(dst: int, payload: bytes):
        mari.send_frame(dst=dst, payload=payload, next_proto=NextProto.DOTBOT_APP)

    return mari, send


def identity_text(ident: dict) -> str:
    """ kid=... pk=... bind=..., as far as known."""
    return "".join(f" {k}={ident[k]}" for k in ("kid", "pk", "bind") if k in ident)


def print_result(r: Result, secrets: bool = False):
    s = r.sizes
    print(
        f"{r.src:016X} s={r.session:02X}: OK m1={s[0]} m2={s[1]} m3={s[2]} m4={s[3]} "
        f"m1->m3 {r.m1_to_m3_ms:.0f} ms (host cpu {r.host_cpu_ms:.1f} ms, "
        f"resent m1 x{r.dup_m1}) key={r.key_id}{identity_text(r.identity)}"
    )
    if secrets:
        print(f"    OSCORE master secret {r.secret.hex()}  salt {r.salt.hex()}")
        print(f"    PRK_out {r.prk_out.hex()}")
    sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("-d", "--device", help="only answer this robot (hex address)")
    parser.add_argument("--conn", help="override conn (mqtt[s]://host:port or serial port)")
    parser.add_argument("--swarm-id", help="override swarm_id (hex)")
    parser.add_argument(
        "-v", "--verbose", action="store_true", help="print every frame and the derived secrets"
    )
    parser.add_argument(
        "--publish",
        action="store_true",
        help="publish live events (frames, sizes, timings; no secrets) to dotbot-lake/<swarm_id>/... on the broker",
    )
    parser.add_argument(
        "--publish-secrets",
        action="store_true",
        help="with --publish: also publish PRK_out and the OSCORE master secret and salt. Demo keys only: "
        "turn it off before any real key is used",
    )
    parser.add_argument(
        "--auto",
        type=float,
        metavar="SECONDS",
        help="trigger a handshake on every known robot this often (without the live page's Run buttons)",
    )
    parser.add_argument(
        "--no-bind",
        action="store_true",
        help="accept a device identity whose kid differs from the radio source address (debug)",
    )
    import zones

    here = os.path.dirname(os.path.abspath(__file__))
    default_zones = os.path.join(here, "zones.toml")  # server/: shipped next to this file
    if not os.path.exists(default_zones):
        default_zones = os.path.join(here, "..", "zones.toml")
    zones.add_arguments(parser, default_zones)
    args = parser.parse_args()

    device = int(args.device, 16) if args.device else None
    conn, swarm_id, user, password = resolve_connection(args.conn, args.swarm_id)
    cfg = mari_config(conn, swarm_id)

    if args.publish_secrets and not args.publish:
        sys.exit("--publish-secrets needs --publish")
    publisher = None
    if args.publish:
        if cfg["adapter"] != "cloud":
            sys.exit("--publish needs a broker conn (mqtt[s]://...)")
        from events import EventPublisher, parse_robot_log

        publisher = EventPublisher(
            cfg["mqtt_host"],
            cfg["mqtt_port"],
            cfg["mqtt_use_tls"],
            user,
            password,
            swarm_id,
            insecure=insecure_requested(),
            on_command=lambda cmd: on_command(cmd),
            secrets=args.publish_secrets,
            on_retained_pos=lambda ev: on_retained_pos(ev),
        )

    lock = threading.Lock()
    turn_done = [None]  # set once the turn lock exists: a finished handshake releases it
    sessions = ResponderSessions(
        log=lambda m: print(m, flush=True),
        on_result=lambda r: (print_result(r, secrets=args.verbose), turn_done[0] and turn_done[0](r.src)),
        on_event=publisher.publish if publisher else None,
        bind=not args.no_bind,
        publish_secrets=args.publish_secrets,
    )
    charger = zones.from_args(
        args, sessions, log=lambda m: print(m, flush=True), on_event=publisher.publish if publisher else None,
        intrude_after_s=INTRUDE_AFTER_S,
    )
    from simpos import SimPositions

    f = charger.field_rect if charger is not None and charger.field_rect else None
    simpos = SimPositions(field_rect=(f["x"], f["y"], f["w"], f["h"])) if f else SimPositions()
    busy = charger.busy if charger is not None else (lambda _dev: False)
    real_pos: dict[int, tuple[int, int, float]] = {}  # robot -> last published STATUS position, time
    handler = charger or sessions
    send = None
    known: dict[int, float] = {}  # robot address -> time.monotonic() last heard or listed
    idents: dict[int, dict] = {}  # robot address -> {kid, pk, derive_ms} from its boot line
    triggers = Triggers()
    from turnlock import TurnLock

    turns = TurnLock()
    turn_done[0] = lambda dev: (turns.done(dev), publish_lock_soon())

    def publish_lock():
        if publisher is not None:
            with lock:
                state = turns.state()
            publisher.publish_lock(state)

    def publish_lock_soon():
        # called from on_result, which runs while `lock` is held: publish from another thread
        threading.Thread(target=publish_lock, daemon=True).start()

    def on_seen(src: int):
        if device is None or src == device:
            known[src] = time.monotonic()

    def known_now() -> list[int]:
        now = time.monotonic()
        return [a for a, t in list(known.items()) if now - t < KNOWN_FOR_S]

    def on_command(cmd: dict, internal: bool = False):
        with lock:
            handled, line = turns.command(cmd)
        if handled:
            print(line, flush=True)
            publish_lock()
            return
        if not internal and isinstance(cmd, dict) and cmd.get("cmd") in ("handshake", "setpos"):
            with lock:
                if cmd.get("cmd") == "setpos" or (cmd.get("target") not in (None, "all")):
                    tgt = str(cmd.get("target", ""))
                    targets = [int(tgt, 16)] if re.fullmatch(r"[0-9A-Fa-f]{16}", tgt) else []
                else:
                    targets = known_now()
                ok = turns.allow(cmd, targets)
            if not ok:
                print(f"cmd: {cmd.get('cmd')} from {str(cmd.get('cid'))[:40]} rejected: not your turn", flush=True)
                if publisher is not None:
                    publisher.publish_lock_event({"ev": "rejected", "cid": str(cmd.get("cid", ""))[:40], "why": "not your turn"})
                return
            publish_lock()
        with lock:
            if isinstance(cmd, dict) and cmd.get("cmd") == "setpos":
                frames, events, line = simpos.command(cmd, known_now(), busy)
            else:
                frames, events, line = triggers.command(cmd, known_now())
        if not line.endswith("(coalesced)"):
            print(line, flush=True)
        if send is None:
            return
        for dst, frame in frames:
            send(dst, frame)
        if publisher is not None:
            for event in events:
                publisher.publish(event)

    def on_log(src: int, line: str):
        if device is not None and src != device:
            return
        event = parse_robot_log(src, line)
        if event is not None:
            if event["ev"] == "robot_id":
                idents[src] = {k: event[k] for k in ("kid", "pk", "derive_ms")}
            if event["ev"] == "zone_left" and charger is not None:
                with lock:
                    charger.robot_left(src)
            publisher.publish(event)

    def on_frame(src: int, next_proto: int, payload: bytes):
        if device is not None and src != device:
            return
        if args.verbose:
            print(f"<- {src:016X} proto=0x{next_proto:02X} {payload.hex()}", flush=True)
        with lock:
            reply = handler.handle(src, payload)
        if reply is not None and send is not None:
            if args.verbose:
                print(f"-> {src:016X} {reply.hex()}", flush=True)
            send(src, reply)

    def on_status(src: int, payload: bytes):
        """A swarmit STATUS frame: the secure-side (real, LH2) position, or none."""
        pos = zones.parse_status(payload)
        if pos is None or (device is not None and src != device):
            return
        with lock:
            if simpos.on_real(src):
                print(f"setpos: {src:016X} has an LH2 position now, simulated one dropped", flush=True)
            if charger is not None:
                charger.on_position(src, *pos)
        last = real_pos.get(src)
        now = time.monotonic()
        moved = last is None or abs(pos[0] - last[0]) + abs(pos[1] - last[1]) >= POS_MOVE_MM
        if publisher is not None and (moved or now - last[2] >= POS_EVERY_S):
            real_pos[src] = (pos[0], pos[1], now)
            publisher.publish({"dev": f"{src:016X}", "ev": "pos", "x": pos[0], "y": pos[1], "pos_src": "lh2"})

    def on_retained_pos(ev: dict):
        """A simulated position left on the broker by an earlier run: keep it on the robot."""
        try:
            if ev.get("pos_src") == "sim" and ev.get("ev") == "pos":
                with lock:
                    simpos.adopt(int(ev["dev"], 16), int(ev["x"]), int(ev["y"]))
        except (KeyError, TypeError, ValueError):
            pass

    mari, send = open_mari(
        cfg, user, password, on_frame, on_log if publisher else None, on_seen,
        on_status if (charger or publisher) else None,
    )
    who = f"{device:016X}" if device is not None else "any robot"
    print(f"EDHOC responder ready, waiting for message_1 from {who} (Ctrl-C to stop)")
    next_auto = time.monotonic() + (args.auto or 0)
    next_second = time.monotonic()
    try:
        while True:
            time.sleep(0.1)
            with lock:
                frames = simpos.due(busy)
            for dst, frame in frames:
                send(dst, frame)
            if time.monotonic() < next_second:
                continue
            next_second = time.monotonic() + 1
            with lock:
                turns.tick()
            publish_lock()
            mari.update()
            if charger is not None:
                with lock:
                    for dev, (x, y) in simpos.positions().items():
                        charger.on_position(dev, x, y)
                    state = charger.state()
                if publisher is not None:
                    publisher.publish_zones(state)
            if args.auto and time.monotonic() >= next_auto:
                next_auto = time.monotonic() + args.auto
                for node in getattr(mari, "nodes", []):
                    on_seen(node.address)
                target = f"{device:016X}" if device is not None else "all"
                on_command({"cmd": "handshake", "target": target}, internal=True)
            if publisher is not None:
                for node in getattr(mari, "nodes", []):
                    on_seen(node.address)
                publisher.publish_robots(
                    {f"{a:016X}": idents.get(a, {}) for a in sorted(known_now())}
                )
    except KeyboardInterrupt:
        pass
    finally:
        if publisher is not None:
            publisher.close()


if __name__ == "__main__":
    main()
