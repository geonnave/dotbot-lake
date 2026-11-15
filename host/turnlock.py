# SPDX-License-Identifier: BSD-3-Clause
"""A shared turn lock for the live page, so a room of viewers can take turns.

Every page sends `{"cmd": "hello", "cid", "name"}` on .../cmd when it connects and
every 30 s, and leaves an MQTT will `{"cmd": "bye", "cid"}` there, so the broker
reports an abrupt drop after its keepalive. A viewer not heard from for
`viewer_ttl_s` is dropped anyway (safety expiry).

- One viewer (or none): free mode, no lock, every command goes through.
- Two or more: lock mode. `{"cmd": "grab", "cid"}` takes the lock if nobody holds
  it, else joins the queue. The holder gets one action: one Run, one Run all, or
  one map drag (the setpos with "final": true, sent on the drop). After it, or
  after `idle_s` without one, the lock passes to the next in the queue.
  Commands from anyone else are rejected ("not your turn").

The cid is not authenticated (public page, no login): anyone can spoof one. The
rate limits in Triggers and SimPositions stay the real protection.
"""

from __future__ import annotations

import re
import time
from dataclasses import dataclass, field
from typing import Callable

CID_RE = re.compile(r"^[A-Za-z0-9_-]{4,40}$")
MAX_VIEWERS = 200


def _name(raw) -> str:
    name = re.sub(r"[^\w .'-]", "", str(raw or ""))[:24].strip()
    return name or "Guest"


@dataclass
class TurnLock:
    idle_s: float = 20.0
    busy_s: float = 12.0  # after the action: hold the lock until the handshake ends, at most this long
    drag_busy_s: float = 8.0  # a drop may or may not start a zone handshake
    viewer_ttl_s: float = 75.0
    clock: Callable[[], float] = time.time
    viewers: dict = field(default_factory=dict)  # cid -> {"name", "seen"}
    holder: dict | None = None  # {"cid", "name", "expires"}
    queue: list = field(default_factory=list)  # [cid, ...]

    def locked(self) -> bool:
        return len(self.viewers) >= 2

    def _pass(self) -> None:
        """The lock goes to the next viewer in the queue (still connected), or is free."""
        self.holder = None
        while self.queue:
            cid = self.queue.pop(0)
            if cid in self.viewers:
                self.holder = {"cid": cid, "name": self.viewers[cid]["name"], "expires": self.clock() + self.idle_s}
                return

    def _remove(self, cid: str) -> None:
        self.viewers.pop(cid, None)
        self.queue = [c for c in self.queue if c != cid]
        if self.holder and self.holder["cid"] == cid:
            self._pass()

    def _settle(self) -> None:
        if not self.locked():
            self.holder, self.queue = None, []

    def tick(self) -> None:
        now = self.clock()
        for cid in [c for c, v in self.viewers.items() if now - v["seen"] > self.viewer_ttl_s]:
            self._remove(cid)
        if self.holder and now >= self.holder["expires"]:
            self._pass()  # idle, or the action's handshake took too long
        self._settle()

    def command(self, cmd: dict) -> tuple[bool, str]:
        """(handled, log line) for a presence or lock command; handled False: not one of ours."""
        kind = cmd.get("cmd") if isinstance(cmd, dict) else None
        if kind not in ("hello", "bye", "grab"):
            return False, ""
        cid = str(cmd.get("cid", ""))
        if not CID_RE.match(cid):
            return True, f"lock: bad cid in {kind}"
        if kind == "hello":
            if cid not in self.viewers and len(self.viewers) >= MAX_VIEWERS:
                return True, "lock: too many viewers"
            self.viewers[cid] = {"name": _name(cmd.get("name")), "seen": self.clock()}
            self.tick()
            return True, f"lock: hello {cid} ({len(self.viewers)} viewers)"
        if kind == "bye":
            self._remove(cid)
            self._settle()
            return True, f"lock: bye {cid} ({len(self.viewers)} viewers)"
        # grab
        self.tick()
        if cid not in self.viewers or not self.locked():
            return True, f"lock: grab {cid} ignored (free mode or unknown viewer)"
        if self.holder and self.holder["cid"] == cid:
            return True, f"lock: grab {cid}, already holds it"
        if self.holder is None:
            self.queue = [c for c in self.queue if c != cid]
            self.holder = {"cid": cid, "name": self.viewers[cid]["name"], "expires": self.clock() + self.idle_s}
            return True, f"lock: {cid} holds the lock"
        if cid not in self.queue:
            self.queue.append(cid)
        return True, f"lock: {cid} queued #{self.queue.index(cid) + 1}"

    def done(self, dev: int) -> None:
        """A handshake ended (ok) on robot `dev`: once every robot of the holder's action is
        done, the lock moves on."""
        h = self.holder
        if not h or "pending" not in h:
            return
        h["pending"].discard(dev)
        if not h["pending"]:
            self._pass()

    def allow(self, cmd: dict, targets=None) -> bool:
        """Whether a robot command (handshake / setpos) may go through. In lock mode only the
        holder's; its action (a handshake, or the final setpos of a drag) passes the lock on."""
        self.tick()
        if not self.locked():
            return True
        cid = str(cmd.get("cid", "")) if isinstance(cmd, dict) else ""
        if not self.holder or self.holder["cid"] != cid:
            return False
        if "pending" in self.holder:
            # the action is running: drags may still move, no second action
            return cmd.get("cmd") == "setpos" and not cmd.get("final")
        if cmd.get("cmd") == "handshake" or (cmd.get("cmd") == "setpos" and cmd.get("final")):
            # keep the lock until the handshake(s) end, so the next person sees this one finish
            drag = cmd.get("cmd") == "setpos"
            self.holder["pending"] = set(targets or [])
            self.holder["expires"] = self.clock() + (self.drag_busy_s if drag else self.busy_s)
            if not self.holder["pending"]:
                self._pass()
        return True

    def state(self) -> dict:
        h = self.holder
        return {
            "v": 1,
            "viewers": len(self.viewers),
            "holder": {"cid": h["cid"], "name": h["name"], "expires": int(h["expires"] * 1000)} if h else None,
            "queue": [{"cid": c, "name": self.viewers[c]["name"]} for c in self.queue if c in self.viewers],
        }
