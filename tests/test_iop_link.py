"""Synthetic IRX and IOP inputs. No disc or Wii toolchain required."""

from contextlib import redirect_stderr
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest

from tools.ioprecomp import ioprecomp, link_irx


class LinkTests(unittest.TestCase):
    def test_unsupported_delay_slot_stops_strict_translation(self):
        ram = bytearray(ioprecomp.RAM_BYTES)
        struct.pack_into("<II", ram, 0x1000, 0x03E00008, 0xF8000000)  # JR, unsupported op 62
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / "bad-delay.bin"
            output = Path(tmp) / "generated"
            snapshot.write_bytes(ioprecomp.MAGIC + struct.pack("<III", 1, 0x1000, len(ram)) + ram)
            stderr = io.StringIO()
            with redirect_stderr(stderr):
                status = ioprecomp.main(["--strict-aot", str(snapshot), str(output)])
            self.assertEqual(status, 2)
            self.assertIn("unsupported R3000 primary opcode", stderr.getvalue())
            self.assertFalse((output / "ioprecomp.strict-aot").exists())

    def module(self):
        return dict(name="test", path="test.irx", version=1, image=bytearray(128),
                    relative_entry=0, relocations=[], code_ranges=[(0, 96)])

    def test_entry_at_offset_zero(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = link_irx.link_modules([self.module()], 0x20000, Path(tmp))
            self.assertEqual(result["entry_roots"], ["0x00020000"])
            for offset in [1, 128]:
                with self.assertRaises(link_irx.LinkError):
                    link_irx.link_modules([dict(self.module(), relative_entry=offset)], 0x20000, Path(tmp))

    def test_relocations_and_exclusions(self):
        # Move a JAL, a LUI/ADDIU pair spanning a signed low half, and a
        # callback pointer. Exclude data, unaligned targets and descriptors.
        m = self.module()
        m["base"] = 0x28000
        values = [0x0C000008, 0x3C020000, 0x24430024, 40, 96, 41, 64]
        struct.pack_into("<7I", m["image"], 0, *values)
        m["relocations"] = [(i * 4, k) for i, k in enumerate([4, 5, 6, 2, 2, 2, 2])]
        link_irx.apply_relocations(m)
        m["tables"] = [dict(offset=64, kind="export", pointers=[0])]
        self.assertEqual(link_irx.relocated_code_roots(m), {0x28020, 0x28024, 0x28028})
        m["image"][10] ^= 0x20  # ADDIU source no longer matches the LUI register.
        self.assertNotIn(0x28024, link_irx.relocated_code_roots(m))

    def test_snapshot_never_inherits_linker_roots(self):
        def image(*roots):
            ram = bytearray(ioprecomp.RAM_BYTES)
            for root in roots:
                struct.pack_into("<II", ram, root, 0x03E00008, 0)  # return and delay slot
            return ioprecomp.MAGIC + struct.pack("<III", 1, roots[0], len(ram)) + ram

        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "iop-irx-linked.bin").write_bytes(image(0x20000, 0x20100))
            (base / "iop-early.bin").write_bytes(image(0x20000))
            report = dict(tool="ps2wii-irx-link", entry_roots=["0x20100"], modules=[])
            (base / "link-report.json").write_text(json.dumps(report), encoding="utf-8")
            out = base / "generated"
            self.assertEqual(ioprecomp.main(["--strict-aot", "--max-instructions", "4",
                                            str(base), str(out)]), 0)
            self.assertIn("iop_00020100_03E00008", (out / "iop_table.cpp").read_text())
