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

It does not touch the robot's state: start the app with `dotbot swarm start`
(or flash with -s) and watch `dotbot swarm monitor` in another terminal for
the robot's side of each handshake.
"""

from __future__ import annotations

import argparse
import os
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from edhoc_frame import MAGIC, Result, ResponderSessions  # noqa: E402


def resolve_connection(conn_flag: str | None, swarm_flag: str | None):
    """(conn, swarm_id, username, password), resolved like `dotbot swarm`."""
    from dotbot.config import load_discovered, resolve_source
    from dotbot.mqtt_tls import broker_credentials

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


def open_mari(conn: str, swarm_id: str | None, username, password, on_frame):
    """A MarilibCloud (broker) or MarilibEdge (serial gateway) and its send function.

    `on_frame(src, payload)` gets every NODE_DATA payload that starts with our
    magic byte. Uses swarmit's own conn-string translation, as pydotbot does.
    """
    from marilib.mari_protocol import NextProto
    from marilib.model import EdgeEvent
    from swarmit.cli.main import DEFAULTS, _conn_to_config

    cfg = {**DEFAULTS, **_conn_to_config(conn, swarm_id)}

    def on_event(event, data):
        if event != EdgeEvent.NODE_DATA:
            return
        payload = bytes(data.payload)
        if payload[:1] != bytes([MAGIC]):
            return
        on_frame(data.header.source, data.header.next_proto, payload)

    if cfg["adapter"] == "cloud":
        from dotbot.mqtt_tls import allow_unverified_broker
        from marilib.communication_adapter import MQTTAdapter
        from marilib.marilib_cloud import MarilibCloud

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


def print_result(r: Result):
    s = r.sizes
    print(
        f"{r.src:016X} s={r.session:02X}: OK m1={s[0]} m2={s[1]} m3={s[2]} m4={s[3]} "
        f"m1->m3 {r.m1_to_m3_ms:.0f} ms (host cpu {r.host_cpu_ms:.1f} ms, "
        f"resent m1 x{r.dup_m1}) key={r.key_id}"
    )
    print(f"    OSCORE master secret {r.secret.hex()}  salt {r.salt.hex()}")
    print(f"    PRK_out {r.prk_out.hex()}")
    sys.stdout.flush()


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("-d", "--device", help="only answer this robot (hex address)")
    parser.add_argument("--conn", help="override conn (mqtt[s]://host:port or serial port)")
    parser.add_argument("--swarm-id", help="override swarm_id (hex)")
    parser.add_argument("-v", "--verbose", action="store_true", help="print every frame")
    parser.add_argument(
        "--legacy-cred",
        action="store_true",
        help="also accept the shared test CRED_I (main-branch lakers-initiator), not address-bound",
    )
    parser.add_argument(
        "--no-bind",
        action="store_true",
        help="accept a device identity whose kid differs from the radio source address (debug)",
    )
    args = parser.parse_args()

    device = int(args.device, 16) if args.device else None
    conn, swarm_id, user, password = resolve_connection(args.conn, args.swarm_id)

    lock = threading.Lock()
    sessions = ResponderSessions(
        log=lambda m: print(m, flush=True),
        on_result=print_result,
        legacy_cred=args.legacy_cred,
        bind=not args.no_bind,
    )
    send = None

    def on_frame(src: int, next_proto: int, payload: bytes):
        if device is not None and src != device:
            return
        if args.verbose:
            print(f"<- {src:016X} proto=0x{next_proto:02X} {payload.hex()}", flush=True)
        with lock:
            reply = sessions.handle(src, payload)
        if reply is not None and send is not None:
            if args.verbose:
                print(f"-> {src:016X} {reply.hex()}", flush=True)
            send(src, reply)

    mari, send = open_mari(conn, swarm_id, user, password, on_frame)
    who = f"{device:016X}" if device is not None else "any robot"
    print(f"EDHOC responder ready, waiting for message_1 from {who} (Ctrl-C to stop)")
    try:
        while True:
            time.sleep(1)
            mari.update()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
