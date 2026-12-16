import contextlib
import io
import json
from pathlib import Path
import struct
import tempfile
import unittest
from unittest.mock import patch
import zlib

from tools import wii_probe as probe


class ProbeTests(unittest.TestCase):
    def test_last_complete_trace_survives_interruption(self):
        entries = {"runtrace.log": (5, 0, False), "runtrace.bak": (6, 0, False)}
        def snapshot(n):
            return f"checkpoint_begin {n}\ntext\ncheckpoint_end {n}\n".encode()
        files = {5: snapshot(13), 6: snapshot(12)}
        def read(first, size):
            if files[first] is None:
                raise ValueError("damaged chain")
            return files[first]
        self.assertEqual(probe.latest_trace(entries, read), (13, "runtrace.log", snapshot(13)))
        for partial in (b"", None, b"checkpoint_begin 13\ntext\n", snapshot(13)[:-1],
                        b"checkpoint_begin 13\ntext\ncheckpoint_end 9\n"):
            files[5] = partial
            self.assertEqual(probe.latest_trace(entries, read), (12, "runtrace.bak", snapshot(12)))
        files[6] = b""
        with self.assertRaisesRegex(ValueError, "No completed"):
            probe.latest_trace(entries, read)
        del entries["runtrace.bak"]
        files[5] = b"checkpoint_be"
        with self.assertRaisesRegex(ValueError, "No completed"):
            probe.latest_trace(entries, read)
        files[5] = b"legacy\n"
        self.assertEqual(probe.latest_trace(entries, read)[0], 0)

    def test_reuse_profile_is_separate_from_evictions(self):
        summary = probe.trace_summary(b"overlay_caller_restored\noverlay_totals references=65 reads=3\n"
                                      b"overlay_pair 10 9 30\noverlay_pair 9 8 4\noverlay_pair 9 ")
        self.assertEqual(summary["overlay_reads"], 3)
        self.assertEqual(summary["overlay_references"], 65)
        self.assertEqual(summary["overlay_reuse_pairs"], [[10, 9, 30], [9, 8, 4]])
        self.assertTrue(summary["overlay_caller_restored"])
        self.assertEqual(summary["overlay_evictions"], [])

    def test_display_request_alone_is_not_a_frame(self):
        summary = probe.trace_summary(b"vector_call_masks_passed\ndisplay_sample copy=16 primitives=27 rgb=000000\n")
        self.assertTrue(summary["vector_call_masks_passed"])
        self.assertEqual(summary["display_sample"], {"copy": 16, "primitives": 27, "first_rgb": "000000"})
        self.assertNotIn("source_picture", summary)
        summary = probe.trace_summary(b"first_display_request_consumed\n")
        self.assertTrue(summary["display_request_consumed"])
        self.assertFalse(summary["framebuffer_copy_observed"])
        summary = probe.trace_summary(b"first_framebuffer_copy vblank=2 width=640 height=480\n")
        self.assertTrue(summary["framebuffer_copy_observed"])

    def test_bitmap_integrity_and_uniform_color(self):
        data = bytearray(54 + 16)
        data[:2] = b"BM"
        struct.pack_into("<I4xIIIIHHI", data, 2, len(data), 54, 40, 2, 2, 1, 24, 0)
        data[-1] = 255  # Padding does not make a solid image non-uniform.
        self.assertFalse(probe.picture_info(data)["nonuniform"])
        data[54] = 127
        self.assertTrue(probe.picture_info(data)["nonuniform"])
        with self.assertRaises(ValueError):
            probe.picture_info(data[:-1])

    def test_eviction_samples_exclude_empty_banks(self):
        summary = probe.trace_summary(
            b"overlay_load n=1 index=3 offset=00000000 bytes=2048 depth=1 evicted=-1\n"
            b"overlay_load n=2 index=4 offset=00000000 bytes=4096 depth=2 evicted=3\n"
            b"overlay_load n=3 index=3 offset=00000000 bytes=2048 depth=1 evicted=4\n")
        self.assertEqual(summary["overlay_load_samples"], [3, 4, 3])
        self.assertEqual(summary["overlay_evictions"], [[4, 3], [3, 4]])

    def test_summary_distinguishes_timing_from_presentations(self):
        trace = (b"boot_complete\noverlay_return module=TEST\n"
                 b"guest_watch frame=15000 pc=00001010 dispatch=100 rendered=0\n"
                 b"guest_stop missing native implementation\nguest_watch frame=15")
        observed = probe.trace_summary(trace)
        self.assertTrue(observed["overlay_return_observed"])
        self.assertEqual(observed["last_sample"]["presentations"], 0)
        self.assertEqual(observed["last_sample"]["guest_vblanks"], 15000)
        self.assertEqual(len(observed["stop_reports"]), 1)
        self.assertIsNone(probe.trace_summary(b"boot_complete\n")["last_sample"])

    def test_reject_inconsistent_overlay(self):
        with tempfile.TemporaryDirectory() as tmp:
            build = Path(tmp)
            folder = build / "ps2wii-overlays"
            (folder / "overlays").mkdir(parents=True)
            bank = folder / "overlays" / "code.bin"
            bank.write_bytes(b"bank")
            index = struct.pack(">4s5I", b"P2WI", 1, 0x922E0000, 17 << 20, 1, 1)
            index += struct.pack(">64s4I96s", b"x", 0, 4, 4, zlib.crc32(b"bank"), b"overlays/code.bin")
            unit = struct.pack(">64sIII", b"x", 1, 0, 0)
            for invalid in (bytes(76), struct.pack(">64sIII", b"x", 1, 0, 1),
                            struct.pack(">64sIII", b"x", 1, 0, 4)):
                (folder / "overlays.idx").write_bytes(index + invalid)
                with self.assertRaises(ValueError):
                    probe.overlay_files(build)
            (folder / "overlays.idx").write_bytes(index[:20] + struct.pack(">I", 2) + index[24:] + unit * 2)
            with self.assertRaisesRegex(ValueError, "Duplicate overlay unit"):
                probe.overlay_files(build)
            (folder / "overlays.idx").write_bytes(index + unit)
            self.assertEqual(probe.overlay_files(build)[1]["overlays/code.bin"], bank)
            v2 = index[:4] + struct.pack(">I", 2) + index[8:]
            for offset in [1, 17 << 20]:
                (folder / "overlays.idx").write_bytes(v2 + struct.pack(">I", offset) + unit)
                with self.assertRaisesRegex(ValueError, "reserved Wii memory"):
                    probe.overlay_files(build)
            (folder / "overlays.idx").write_bytes(v2 + struct.pack(">I", 2 << 20) + unit)
            self.assertEqual(probe.overlay_files(build)[1]["overlays/code.bin"], bank)
            bank.write_bytes(b"fail")
            with self.assertRaisesRegex(ValueError, "does not match"):
                probe.overlay_files(build)

    def test_stale_trace_prevents_launch(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(probe.subprocess, "Popen") as launch:
            base = Path(tmp)
            nonce = bytes(16)
            (base / "disc.json").write_text(json.dumps({"nonce": nonce.hex()}))
            (base / "ps2wii-overlay-aot-probe.dol").write_bytes(b"fixture")
            (base / "staged.json").write_text(json.dumps({"BOOT.DOL": probe.hashlib.sha256(b"fixture").hexdigest()}))
            with (base / "sd.raw").open("wb") as card:
                card.seek(2 * probe.SECTOR)
                card.write(probe.STAMP + nonce)
                card.seek(probe.position(4))
                card.write(probe.short_entry("RUNTRACELOG", 7, 4))
            with self.assertRaisesRegex(ValueError, "Existing run trace"):
                probe.run(base, base, base / "unused", 1)
            launch.assert_not_called()

    def test_fragmented_trace(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            with (base / "sd.raw").open("wb") as card:
                card.seek(probe.RESERVED * probe.SECTOR)
                card.write(struct.pack("<9I", 0, 0, probe.EOC, probe.EOC, probe.EOC,
                                       8, 0, 0, probe.EOC))
                for cluster, alias, start in [(2, "APPS       ", 3), (3, "PS2WII     ", 4)]:
                    card.seek(probe.position(cluster))
                    card.write(probe.short_entry(alias, start))
                card.seek(probe.position(4))
                card.write(probe.short_entry("RUNTRACELOG", 5, probe.CLUSTER + 3))
                card.write(probe.short_entry("FIRST   BMP", 5, 3 * probe.CLUSTER))
                card.seek(probe.position(5))
                card.write(b"x" * probe.CLUSTER)
                card.seek(probe.position(8))
                card.write(b"end".ljust(probe.CLUSTER, b"\0"))
            with contextlib.redirect_stdout(io.StringIO()) as captured:
                probe.inspect(base, None)
            self.assertEqual(captured.getvalue(), "x" * probe.CLUSTER + "end\n")
            with contextlib.redirect_stdout(io.StringIO()) as captured:
                probe.inspect(base, None, summary_only=True)
            self.assertIn("Truncated", json.loads(captured.getvalue())["picture_error"])

    def test_nested_vu_capture(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            name = "1234567890abcdef_0008.bin"
            payload = bytes(range(256)) * 64
            (base / "staged.json").write_text("{}")
            with (base / "sd.raw").open("wb") as card:
                card.seek(probe.RESERVED * probe.SECTOR)
                card.write(struct.pack("<10I", 0, 0, *([probe.EOC] * 6), 9, probe.EOC))
                for cluster, alias, start in [(2, "APPS       ", 3), (3, "PS2WII     ", 4)]:
                    card.seek(probe.position(cluster))
                    card.write(probe.short_entry(alias, start))
                card.seek(probe.position(4))
                card.write(probe.short_entry("RUNTRACELOG", 5, 5))
                card.write(probe.long_name("vu-recordings", "VU-REC~1   "))
                card.write(probe.short_entry("VU-REC~1   ", 6))
                card.seek(probe.position(5))
                card.write(b"trace")
                card.seek(probe.position(6))
                card.write(probe.long_name("vu1-recordings", "VU1-RE~1   "))
                card.write(probe.short_entry("VU1-RE~1   ", 7))
                card.seek(probe.position(7))
                card.write(probe.long_name(name, "CAPTUR~1BIN"))
                card.write(probe.short_entry("CAPTUR~1BIN", 8, len(payload)))
                card.seek(probe.position(8))
                card.write(payload)
            out = base / "export"
            with contextlib.redirect_stdout(io.StringIO()):
                probe.inspect(base, out)
            self.assertEqual((out / "vu-recordings" / "vu1-recordings" / name).read_bytes(), payload)
