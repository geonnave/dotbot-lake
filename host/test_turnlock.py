#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Offline test of the live page's turn lock (host/turnlock.py).

    python host/test_turnlock.py        # or: python -m pytest host/test_turnlock.py
"""

from __future__ import annotations

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from turnlock import TurnLock  # noqa: E402


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def lock_with(*cids):
    clock = Clock()
    lk = TurnLock(clock=clock)
    for c in cids:
        lk.command({"cmd": "hello", "cid": c, "name": f"Otter {c}"})
    return lk, clock


RUN = {"cmd": "handshake", "target": "all"}


def run(cid):
    return {**RUN, "cid": cid}


def test_free_mode_with_one_viewer():
    lk, _ = lock_with("aaaa")
    assert not lk.locked()
    assert lk.allow(run("aaaa"))
    assert lk.allow(RUN)  # no cid at all: still fine in free mode
    lk.command({"cmd": "grab", "cid": "aaaa"})
    assert lk.state()["holder"] is None


def test_lock_mode_and_queue_order():
    lk, _ = lock_with("aaaa", "bbbb", "cccc")
    assert lk.locked()
    assert not lk.allow(run("aaaa"))  # nobody holds it: nobody may act
    for c in ("bbbb", "aaaa", "cccc"):
        lk.command({"cmd": "grab", "cid": c})
    st = lk.state()
    assert st["viewers"] == 3
    assert st["holder"]["cid"] == "bbbb"
    assert [q["cid"] for q in st["queue"]] == ["aaaa", "cccc"]
    lk.command({"cmd": "grab", "cid": "aaaa"})  # grabbing twice does not queue twice
    assert [q["cid"] for q in lk.state()["queue"]] == ["aaaa", "cccc"]


def test_one_action_then_pass():
    lk, _ = lock_with("aaaa", "bbbb")
    lk.command({"cmd": "grab", "cid": "aaaa"})
    lk.command({"cmd": "grab", "cid": "bbbb"})
    assert lk.allow(run("aaaa"))
    assert lk.holder["cid"] == "bbbb"
    assert not lk.allow(run("aaaa"))  # only one action


def test_drag_counts_on_drop():
    lk, _ = lock_with("aaaa", "bbbb")
    lk.command({"cmd": "grab", "cid": "aaaa"})
    lk.command({"cmd": "grab", "cid": "bbbb"})
    mv = {"cmd": "setpos", "target": "35DDE85B43ECA461", "x": 1, "y": 2, "cid": "aaaa"}
    assert lk.allow(mv) and lk.allow(mv)
    assert lk.holder["cid"] == "aaaa"
    assert lk.allow({**mv, "final": True})
    assert lk.holder["cid"] == "bbbb"


def test_last_holder_frees_the_lock():
    lk, _ = lock_with("aaaa", "bbbb")
    lk.command({"cmd": "grab", "cid": "aaaa"})
    assert lk.allow(run("aaaa"))
    assert lk.holder is None


def test_idle_timeout_passes():
    lk, clock = lock_with("aaaa", "bbbb")
    lk.command({"cmd": "grab", "cid": "aaaa"})
    lk.command({"cmd": "grab", "cid": "bbbb"})
    clock.t += 19.5
    lk.tick()
    assert lk.holder["cid"] == "aaaa"
    clock.t += 1
    lk.tick()
    assert lk.holder["cid"] == "bbbb"
    assert lk.holder["expires"] == clock.t + 20


def test_bye_removes_holder_and_queued():
    lk, _ = lock_with("aaaa", "bbbb", "cccc")
    for c in ("aaaa", "bbbb", "cccc"):
        lk.command({"cmd": "grab", "cid": c})
    lk.command({"cmd": "bye", "cid": "bbbb"})
    assert [q["cid"] for q in lk.state()["queue"]] == ["cccc"]
    lk.command({"cmd": "bye", "cid": "aaaa"})  # holder's will message
    # one viewer left: free mode again
    assert not lk.locked() and lk.holder is None and lk.state()["queue"] == []
    assert lk.allow(run("cccc"))


def test_bye_of_holder_passes_when_still_locked():
    lk, _ = lock_with("aaaa", "bbbb", "cccc")
    lk.command({"cmd": "grab", "cid": "aaaa"})
    lk.command({"cmd": "grab", "cid": "cccc"})
    lk.command({"cmd": "bye", "cid": "aaaa"})
    assert lk.holder["cid"] == "cccc"


def test_silent_viewer_expires():
    lk, clock = lock_with("aaaa", "bbbb")
    clock.t += 40
    lk.command({"cmd": "hello", "cid": "aaaa", "name": "x"})  # aaaa re-sends, bbbb does not
    clock.t += 40
    lk.tick()
    assert list(lk.viewers) == ["aaaa"] and not lk.locked()


def test_rejects_non_holder_and_bad_cid():
    lk, _ = lock_with("aaaa", "bbbb")
    lk.command({"cmd": "grab", "cid": "aaaa"})
    assert not lk.allow(run("bbbb"))
    assert not lk.allow(RUN)
    handled, line = lk.command({"cmd": "hello", "cid": "x y!", "name": "z"})
    assert handled and "bad cid" in line
    assert lk.command(RUN) == (False, "")


def test_name_is_cleaned():
    lk, _ = lock_with()
    lk.command({"cmd": "hello", "cid": "aaaa", "name": "<b>Otter</b> 42" * 5})
    assert "<" not in lk.viewers["aaaa"]["name"] and len(lk.viewers["aaaa"]["name"]) <= 24


if __name__ == "__main__":
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            fn()
            print(f"ok {name}")
