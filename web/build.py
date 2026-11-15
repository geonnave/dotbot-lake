#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-3-Clause
"""Build the dotbot-lake live page: copy site/ to --out and stamp asset URLs.

    python3 web/build.py --out /tmp/site

Plain static files, no bundler. The broker login (data/viewer.json) is not
part of the build: the server writes it (geo-apps infra/bootstrap.sh).
"""

import argparse
import os
import shutil
import subprocess
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def build_id() -> str:
    try:
        rev = subprocess.run(
            ["git", "-C", HERE, "rev-parse", "--short", "HEAD"], capture_output=True, text=True, check=True
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        rev = "dev"
    return f"{rev}-{time.strftime('%Y%m%d%H%M%S')}"


def main():
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("--out", required=True)
    args = parser.parse_args()
    src = os.path.join(HERE, "site")
    os.makedirs(args.out, exist_ok=True)
    stamp = build_id()
    for name in sorted(os.listdir(src)):
        path = os.path.join(src, name)
        if not os.path.isfile(path) or os.path.islink(path):
            continue
        dst = os.path.join(args.out, name)
        if name.endswith(".html"):
            with open(path, encoding="utf-8") as f:
                text = f.read().replace("__BUILD__", stamp)
            with open(dst, "w", encoding="utf-8") as f:
                f.write(text)
        else:
            shutil.copyfile(path, dst)
    print(f"built {args.out} ({stamp})")


if __name__ == "__main__":
    main()
