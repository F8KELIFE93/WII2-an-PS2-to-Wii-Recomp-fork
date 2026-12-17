#!/usr/bin/env python3
"""Update a make dependency only when the Wii build inputs change."""

from __future__ import annotations

import os
from pathlib import Path
import sys


KEYS = (
    "STRICT_AOT",
    "BOOT_DIAGNOSTICS",
    "CODE_OVERLAYS",
    "PS2WII_GAME_OBJECTS",
    "PS2WII_GENERATED",
    "PS2WII_OVERLAY_PLAN",
    "PS2WII_VU_GENERATED",
    "PS2WII_IOP_GENERATED",
    "DEVKITPRO",
    "DEVKITPPC",
    "CXX",
    "MACHDEP",
    "WII_CXXFLAGS",
)


def main() -> int:
    if len(sys.argv) < 2 or sys.argv[2:] not in ([], ["--overlays"]):
        print("usage: write_build_config.py <stamp-path> [--overlays]", file=sys.stderr)
        return 2

    stamp = Path(sys.argv[1])
    keys = ("PS2WII_OVERLAY_PROFILES", "PS2WII_OVERLAY_SLOT_BASE", "PS2WII_OVERLAY_SLOT_BYTES",
            "PS2WII_REUSE_PROFILE") if len(sys.argv) == 3 else KEYS
    payload = "".join(f"{key}={os.environ.get(key, '')}\n" for key in keys).encode("utf-8")
    try:
        if stamp.read_bytes() == payload:
            return 0
    except FileNotFoundError:
        pass

    stamp.parent.mkdir(parents=True, exist_ok=True)
    temporary = stamp.with_name(stamp.name + ".tmp")
    temporary.write_bytes(payload)
    os.replace(temporary, stamp)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
