"""Compile a title-specific controller profile for the Wii input bridge."""

import json
from pathlib import Path
import struct


# Index = bit number in ps2wii::input::Button. The runner converts to pad wire order.
BUTTONS = ("cross", "circle", "square", "triangle", "l1", "r1", "l2", "r2",
           "start", "select", "l3", "r3", "up", "down", "left", "right")


def _unique(pairs):
    obj = {}
    for key, value in pairs:
        if key in obj:
            raise ValueError(f"Duplicate input setting {key!r}")
        obj[key] = value
    return obj


def _choice(value, choices, name):
    if value not in choices:
        raise ValueError(f"Invalid {name}. Choose from {', '.join(choices)}")
    return choices.index(value)


def _axis(spec):
    if not isinstance(spec, dict) or set(spec) != {"axis", "center", "span"}:
        raise ValueError("Each gyro direction requires axis, center and signed span")
    if (any(type(spec[k]) is not int or not -32768 <= spec[k] <= 32767 for k in ("center", "span"))
            or not spec["span"]):
        raise ValueError("Gyro calibration requires signed 16-bit values and a nonzero span")
    return struct.pack(">Bhh", _choice(spec["axis"], ("x", "y", "z"), "gyro axis"), spec["center"], spec["span"])


def compile_profile(path: Path, boot: str) -> bytes:
    if path.stat().st_size > 16384:
        raise ValueError("Input profile exceeds 16 KiB")
    config = json.loads(path.read_text(encoding="utf-8"), object_pairs_hook=_unique)
    fields = {"boot", "primary", "aim", "gyro", "balance_board", "zapper_trigger", "buttons"}
    if not isinstance(config, dict) or set(config) - fields:
        raise ValueError("Unknown input profile settings or invalid object")
    if (not boot or len(boot) > 255 or not boot.isascii() or "\0" in boot or config.get("boot") != boot):
        raise ValueError("Input profile boot argument does not match this title")
    primary = _choice(config.get("primary", "auto"), ("auto", "remote", "gamecube"), "primary controller")
    aim = _choice(config.get("aim", "stick"), ("stick", "ir", "motion_plus"), "aim")
    board = _choice(config.get("balance_board", "off"), ("off", "left_stick"), "balance_board")
    trigger = _choice(config.get("zapper_trigger", "off"), BUTTONS + ("off",), "zapper trigger")
    if primary == 2 and (aim or trigger != len(BUTTONS)):
        raise ValueError("Remote aiming and Zapper input require a remote or auto primary")
    gyro = bytes(10)
    if aim == 2:
        values = config.get("gyro")
        if not isinstance(values, dict) or set(values) != {"horizontal", "vertical"}:
            raise ValueError("MotionPlus requires horizontal and vertical gyro calibration")
        gyro = _axis(values["horizontal"]) + _axis(values["vertical"])
        if gyro[0] == gyro[5]:
            raise ValueError("MotionPlus requires distinct axes")
    elif "gyro" in config:
        raise ValueError("Gyro calibration requires motion_plus aiming")
    bindings = config.get("buttons", {})
    if not isinstance(bindings, dict) or set(bindings) - set(BUTTONS):
        raise ValueError("Unknown button or invalid button map")
    mapped = bytes(_choice(bindings.get(key, key), BUTTONS + ("off",), key) for key in BUTTONS)
    return b"P2C1" + bytes((primary, aim, trigger, board)) + gyro + mapped + boot.encode("ascii")
