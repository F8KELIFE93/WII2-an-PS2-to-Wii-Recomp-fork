"""Correlate private EE thread samples with XFF2 functions and direct calls."""

import argparse
import json
from pathlib import Path
import struct


def read_xff(data):
    """Read the symbol-bearing layout handled by recomp/xff2.hpp, without loading code."""
    if len(data) < 0x50 or data[:4] != b"xff2":
        raise ValueError("Expected an XFF2 module")
    size = struct.unpack_from("<I", data, 0x14)[0]
    if not 0x50 <= size <= len(data):
        raise ValueError("Invalid XFF2 file size")

    def check(offset, length):
        if offset < 0 or length < 0 or offset + length > size:
            raise ValueError("XFF2 field outside file")
        return offset

    def word(offset):
        return struct.unpack_from("<I", data, check(offset, 4))[0]

    def table(field, length):
        return check(word(field) - 0x40010000, length)

    def string(offset, limit):
        end = data.find(b"\0", check(offset, 1), min(offset + 1024, limit))
        if end < 0:
            raise ValueError("Invalid XFF2 string")
        return data[offset:end].decode("ascii", "replace")

    nsym, nrel, nsec = word(0x24), word(0x38), word(0x40)
    if not 0 < nsec <= 1024 or nrel > 1024:
        raise ValueError("Unsupported XFF2 table counts")
    symbols, strings = table(0x28, nsym * 16), table(0x2C, 1)
    sections, rels = table(0x30, nsec * 32), table(0x3C, nrel * 28)
    indices, names = table(0x44, nsec * 4), table(0x48, 1)
    text = str_end = None
    for i in range(nsec):
        name = string(names + word(indices + 4 * i), size)
        p = sections + 32 * i
        length, kind, start = word(p + 8), word(p + 16), word(p + 28)
        if name == ".text" and kind == 1 and length:
            if text or start != table(p + 4, length) or start % 4 or length % 4:
                raise ValueError("Unsupported XFF2 code layout")
            text = i, start, start + length
        if name == ".strtab" and kind == 3 and length:
            if str_end is not None:
                raise ValueError("Ambiguous symbol string table")
            str_end = check(strings, length) + length
    if text is None or str_end is None:
        raise ValueError("Missing XFF2 code or symbol strings")
    section, start, end = text
    functions, calls, labels = {}, {}, []
    for i in range(nsym):
        p = symbols + 16 * i
        label = string(strings + word(p), str_end)
        labels.append(label)
        offset, info = start + word(p + 4), word(p + 12)
        if label and info >> 16 == section and info & 15 == 2 and offset < end and not offset % 4:
            functions.setdefault(offset, []).append(label)

    for i in range(nrel):
        p = rels + 28 * i
        if word(p) != 9 or word(p + 8) != section:
            continue
        count = word(p + 4)
        items = check(word(p + 20), count * 8)
        for j in range(items, items + count * 8, 8):
            site, info = start + word(j), word(j + 4)
            if info & 255 != 4:  # R_MIPS_26
                continue
            if site % 4 or site >= end or info >> 8 >= nsym:
                raise ValueError("Invalid XFF2 jump relocation")
            label = labels[info >> 8]
            if label and word(site) >> 26 == 3:  # JAL writes RA, J does not.
                if site in calls and calls[site] != label:
                    raise ValueError("Conflicting XFF2 call labels")
                calls[site] = label
    return start, end, functions, calls


def correlate(module, threads, thread_id, callee):
    """Return all possible bases with independent evidence from another thread."""
    start, end, functions, calls = module
    entries = {t["id"]: int(t["entry"], 16) for t in threads if t.get("entry")}
    targets = [t for t in threads if t["id"] == thread_id and t.get("entry") and t.get("ra")]
    if len(targets) != 1 or len(entries) != sum(bool(t.get("entry")) for t in threads):
        raise ValueError("Need distinct thread IDs and a sampled entry and RA for the target")
    entry, ra = entries[thread_id], int(targets[0]["ra"], 16)
    if not 0 < entry < 2**32 or not 0 < ra < 2**32 or (entry | ra) & 3:
        raise ValueError("Invalid EE address")
    for site, name in sorted(calls.items()):
        if name != callee:
            continue
        base = ra - 8 - site  # MIPS return follows the delay slot.
        if base < 0 or base + end > 2**32 or not start <= entry - base < end:
            continue
        anchors = {i: functions[a - base] for i, a in entries.items()
                   if i != thread_id and a != entry and a - base in functions}
        if anchors:
            nearby = [label for pos, label in sorted(calls.items()) if site - 128 <= pos < site]
            match = {"candidate_base": hex(base), "thread": thread_id, "entry_offset": hex(entry - base),
                     "call_offset": hex(site), "callee": name, "other_entries": anchors,
                     "preceding_static_calls": nearby}
            if "ra_base" in targets[0]:
                # Zero means resident code or an unresolved location, never proof of a match.
                for key in ("entry_base", "ra_base"):
                    observed = int(targets[0][key], 16)
                    match[key + "_matches"] = observed == base if observed else None
            yield match


def select_sample(observations, frame):
    samples = observations["activity_samples"]
    if frame is None:
        if not samples:
            raise ValueError("No retained activity sample")
        frame = samples[-1]["guest_vblanks"]
    snapshot = observations.get("ee_snapshots", {}).get(f"ee{frame:06d}.bin")
    if snapshot:
        threads = [dict(t, ra=t["registers"][31]) for t in snapshot["threads"]]
        return {"guest_vblanks": frame, "threads": threads}
    for sample in samples:
        if sample["guest_vblanks"] == frame:
            return sample
    raise ValueError("Requested activity sample missing")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("observations", type=Path)
    parser.add_argument("module", type=Path)
    parser.add_argument("--thread", required=True, type=int)
    parser.add_argument("--callee", required=True)
    parser.add_argument("--vblank", type=int, help="default to the last retained sample")
    args = parser.parse_args()
    try:
        sample = select_sample(json.loads(args.observations.read_text(encoding="utf-8")), args.vblank)
        matches = list(correlate(read_xff(args.module.read_bytes()), sample["threads"],
                                 args.thread, args.callee))
        if not matches:
            raise ValueError("No direct call corroborated by a second thread entry")
        print(json.dumps({"guest_vblanks": sample["guest_vblanks"], "candidates": matches}, indent=2))
    except (OSError, ValueError, KeyError, TypeError, IndexError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
